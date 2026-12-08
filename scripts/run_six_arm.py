"""Run 35 construction questions and 15 paired TAT-QA questions in six arms."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import importlib
from pathlib import Path
import sys

from dotenv import dotenv_values

from fibo_hybridqa import feedback_workflow as feedback
from fibo_hybridqa import fibo_metric_mapping as mapping
from fibo_hybridqa import metric_scope, monetary_feedback as money
from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa import restatement_headers as headers
from fibo_hybridqa import six_arm_agent
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.frozen_runtime import model_signature
from fibo_hybridqa.schema_workflow import export_owl

from raw_source_react_v2 import raw_react
from run_feedback_pipeline import predict, replay_calls, require
from run_pipeline import (ENV, ROOT, analyze, digest, draft, evaluate, load_datasets,
                          pin, prepare_sample, read, reason, save, sha, table_digests, write_jsonl)

ARMS = ("raw_react", "without_composition", "without_function_module",
        "without_iterative_refinement", "without_fibo", "pipeline")
METRIC = Path("D:/研究生/知识图谱/数据集/TAT-QA/tatqa_metric.py")
CONFIG = ROOT / "configs/six_arm_35_15.json"


def build(directory, runtime, records, sources):
    graphs, audit = {}, {}
    for record in records:
        cid = record["context_id"]
        _, base, details = runtime.build_views(record)
        source = sources[cid]
        foundation = feedback.extract_basis(source, runtime.schema)
        graph = feedback.bind_basis(base, source, foundation)
        require(not feedback.check_basis(graph, source, foundation), f"Invalid bindings {cid}")
        graph = money.annotate_graph(graph, source, runtime.schema)
        graph, _, columns = headers.bind(graph, source, runtime.schema)
        graphs[cid], changes = metric_scope.bind(graph, source, runtime.schema)
        audit[cid] = {"observations": len(graphs[cid]["observations"]), "base": details,
                      "restatement_headers": columns, "metric_bindings": changes}
    require(set(graphs) == set(sources), "Missing graph context")
    save(directory / "graphs.json", graphs)
    save(directory / "graph_audit.json", audit)
    return graphs


def selected_gold(config, data):
    answers = {}
    for spec in config["inference"]:
        raw = data[spec["split"]][spec["uid"]]
        for item in spec["questions"]:
            gold, = (q for q in raw["questions"] if q["order"] == item["order"])
            answers[item["id"]] = {**gold, "stratum": item["stratum"]}
    return answers


def score(metric_module, prediction, gold):
    answer = ((prediction["execution"] or {}).get("answer") or {})
    value = answer.get("value")
    if isinstance(value, list):
        value = [str(item.get("value")) if isinstance(item, dict) else str(item) for item in value]
    elif value is not None:
        value = str(value)
    scorer = metric_module.TaTQAEmAndF1()
    # All model runs were instructed to produce normalized numbers. Do not use the gold scale to adjust them.
    scorer(gold, value, answer.get("scale") or "")
    em, f1, _, _ = scorer.get_overall_metric()
    return {"answer": value, "predicted_scale": answer.get("scale") or "", "em": em, "f1": f1}


def parallel(items, fn, workers):
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(fn, items))


def assemble_views(graphs, sources, mapping_record):
    views = {}
    for cid, graph in graphs.items():
        rdf, rows, typed = mapping.project(graph, sources[cid], mapping_record, enabled=True)
        if typed:
            views[cid] = {"rdf": rdf, "records": rows, "mapping": mapping_record,
                          "proof": mapping.proof_for(sources[cid], mapping_record)}
    return views


def train(output, runtime, sources, graphs, questions, references, env, workers):
    first = basis.compose_basis_function()
    # Monetary rules were already validated before this round. Only add the audited reporting check later.
    def phase(function):
        return parallel(questions, lambda q: predict(runtime, function, sources, graphs, [q], env)[0], workers)
    print("Run all 35 construction questions before the Judge update", flush=True)
    baseline = phase(first)
    write_jsonl(output / "first_round_traces.jsonl", baseline)
    save(output / "first_round_evaluation.json", evaluate(baseline, references, sources))
    patch = feedback.judge_function(baseline)
    require(patch is not None, "The 35-question round did not reproduce the targeted fault")
    revised = feedback.apply_function_patch(first, patch)
    replay = replay_calls(baseline, revised, sources, graphs)
    trigger = patch["trigger"]
    target, = (case for case in replay if (case["case_id"], case["event_index"]) ==
                (trigger["case_id"], trigger["event_index"]))
    require((target["after_failure"] or {}).get("code") == "mixed_reporting_basis",
            "Repair did not block the actual mixed-basis calculation")
    print("Replay all 35 construction questions with the repaired function", flush=True)
    refined = phase(revised)
    write_jsonl(output / "repaired_traces.jsonl", refined)
    save(output / "repaired_evaluation.json", evaluate(refined, references, sources))
    save(output / "repair.json", {"patch": patch, "same_call_replay": replay})
    return first, revised, patch


def run(args):
    config_path, prepared, output = args.config.resolve(), args.prepared.resolve(), args.output.resolve()
    config = read(config_path)
    locked = read(prepared / "inputs.json")
    require(locked["config_sha256"] == sha(config_path) and output.is_relative_to(ROOT)
            and (not output.exists() or not any(output.iterdir())), "Inputs or output changed")
    env = dotenv_values(ENV)
    parent_path = ROOT / config["parent_release"]
    parent = ScopedEvidenceRuntime(parent_path, env)
    paths, data = load_datasets(config["train"] + config["inference"])
    require(locked["dataset_sha256"] == {k: sha(v) for k, v in paths.items()}, "Dataset changed")
    require(not table_digests(config["train"], data) & table_digests(config["inference"], data), "Overlapping corpus")
    train_sources, train_q, train_refs = prepare_sample(config["train"], data)
    test_sources, test_q, _ = prepare_sample(config["inference"], data)
    require(len(train_q) == 35 and len(test_q) == 15, "Counts are not 35/15")
    output.mkdir(parents=True, exist_ok=True)
    build_dir, test_dir = output / "train", output / "test"
    build_dir.mkdir()
    test_dir.mkdir()
    records = read(prepared / "train/records.json")
    requirements = analyze(config["task"], records, train_q, [])
    save(build_dir / "requirements.json", requirements)
    schema, candidates = draft(requirements, records, ROOT / parent.manifest["resources"]["fibo_ontology_index"],
                               parent.schema["namespace"])
    original = deepcopy(parent.schema)
    schema = {**original, "vocabulary": schema["vocabulary"], "unresolved": schema["unresolved"],
              "schema_version": "six-arm-35-15"}
    save(build_dir / "fibo_candidates.json", candidates)
    save(build_dir / "schema.json", schema)
    export_owl(schema, build_dir / "task.owl")
    validation = reason(build_dir / "task.owl")
    save(build_dir / "schema_validation.json", validation)
    require(validation["status"] == "passed", "Task OWL verification failed")
    seed = {**parent.manifest, "version": "six-arm-35-15"}
    pin(seed, output / "construction_release.json", {"schema": build_dir / "schema.json"})
    runtime = ScopedEvidenceRuntime(output / "construction_release.json", env)
    training_graphs = build(build_dir, runtime, records, train_sources)
    first, refined, patch = train(build_dir, runtime, train_sources, training_graphs, train_q, train_refs, env, args.workers)
    # The comparison's full function uses targeted basis checks; the unit operator is fixed across both iteration arms.
    for function in (first, refined):
        for op, steps in function["operations"].items():
            at = 1 if steps[0] == basis.FUNCTION_RULE else 0
            steps.insert(at, money.CHECK)

    for name, definition in (("first", first), ("refined", refined)):
        path = build_dir / f"{name}_function.json"
        save(path, definition)
        pin(seed, output / f"{name}_release.json", {"schema": build_dir / "schema.json", "monetary_function": path},
            [Path(__file__), Path(six_arm_agent.__file__), config_path, build_dir / "repair.json"])
    versions = {name: ScopedEvidenceRuntime(output / f"{name}_release.json", env)
                for name in ("first", "refined")}
    require(versions["first"].schema == versions["refined"].schema, "Test schema drift")
    functions = {name: read(ROOT / version.manifest["resources"]["monetary_function"])
                 for name, version in versions.items()}
    graphs = build(test_dir, versions["refined"], read(prepared / "inference/records.json"), test_sources)
    gold = selected_gold(config, data)
    mapping_record = read(ROOT / config["typing_config"])["mapping"]
    views = assemble_views(graphs, test_sources, mapping_record)
    sys.path.insert(0, str(METRIC.parent))
    official = importlib.import_module("tatqa_metric")
    require(Path(official.__file__).resolve() == METRIC.resolve(), "Unexpected metric implementation")
    save(output / "manifest.json", {**locked, "model_sha256": model_signature(env),
         "metric_sha256": sha(METRIC), "construction_contexts": len(train_sources), "test_contexts": len(test_sources),
         "training_questions": len(train_q), "test_questions": len(test_q), "graph_digest": digest(graphs),
         "releases": {name: sha(output / f"{name}_release.json") for name in ("first", "refined")},
         "arms": list(ARMS), "fibo_contexts": list(views)})
    print("Run 90 paired test predictions across six arms", flush=True)

    def one(job):
        arm, q = job
        cid = q["context_id"]
        source, graph, question = test_sources[cid], graphs[cid], q["question"]
        client = ModelClient(env)
        try:
            if arm == "raw_react":
                trace = raw_react(source, question, client, max_turns=6)
            else:
                version = "first" if arm == "without_iterative_refinement" else "refined"
                trace = six_arm_agent.run(versions[version], functions[version],
                                          graph, source, question, client,
                                          operations=arm != "without_function_module",
                                          compose=arm not in {"without_composition", "without_function_module"},
                                          fibo=views.get(cid) if arm not in {"without_fibo", "without_function_module"} else None)
        finally:
            client.close()
        scores = score(official, trace, gold[q["id"]])
        return {"arm": arm, "id": q["id"], "stratum": gold[q["id"]]["stratum"],
                "trace": trace, **scores}

    rows = parallel([(arm, q) for q in test_q for arm in ARMS], one, args.workers)
    require(len(rows) == 90 and len({(r["arm"],r["id"]) for r in rows}) == 90, "Missing paired rows")
    write_jsonl(output / "traces.jsonl", rows)
    scores = {}
    for arm in ARMS:
        hits = [row for row in rows if row["arm"] == arm]
        scores[arm] = {"n": len(hits), "em": sum(r["em"] for r in hits) / len(hits),
                       "f1": sum(r["f1"] for r in hits) / len(hits),
                       "failures": dict(Counter((r["trace"]["failure"] or {}).get("code", "none") for r in hits)),
                       "fibo_calls": sum((e.get("action") or {}).get("action") == "lookup_fibo"
                                         for r in hits for e in r["trace"]["events"])}
    save(output / "report.json", {"results": scores, "patch": patch, "training": {
        "first": read(build_dir / "first_round_evaluation.json")["strict_correct"],
        "refined": read(build_dir / "repaired_evaluation.json")["strict_correct"], "n": len(train_q)},
        "rows": [{k: v for k,v in row.items() if k!="trace"} for row in rows]})
    print(scores, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=CONFIG)
    cli.add_argument("--prepared", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--workers", type=int, default=6)
    run(cli.parse_args())
