"""Resume the test stage from the two frozen 35-question construction outputs."""
import argparse
from collections import Counter
import importlib
from pathlib import Path
import sys

from dotenv import dotenv_values

from fibo_hybridqa import six_arm_agent
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.frozen_runtime import model_signature

from raw_source_react_v2 import raw_react
from run_feedback_pipeline import require
from run_pipeline import ENV, ROOT, digest, load_datasets, prepare_sample, read, save, sha, write_jsonl
from run_six_arm import ARMS, CONFIG, METRIC, assemble_views, build, parallel, score, selected_gold


def run(config_path, prepared, construction, output, workers):
    config = read(config_path)
    locked = read(prepared / "inputs.json")
    require(sha(config_path) == locked["config_sha256"], "Locked configuration changed")
    require(not output.exists() or not any(output.iterdir()), "Choose a fresh test output")
    output.mkdir(parents=True, exist_ok=True)
    env = dotenv_values(ENV)
    paths, datasets = load_datasets(config["train"] + config["inference"])
    require(locked["dataset_sha256"] == {k: sha(v) for k, v in paths.items()}, "Locked dataset changed")
    sources, questions, _ = prepare_sample(config["inference"], datasets)
    require(len(questions) == 15, "Expected fifteen locked test questions")
    versions = {name: ScopedEvidenceRuntime(construction / f"{name}_release.json", env)
                for name in ("first", "refined")}
    require(versions["first"].schema == versions["refined"].schema, "Schema differs across arms")
    functions = {name: read(ROOT / version.manifest["resources"]["monetary_function"])
                 for name, version in versions.items()}
    training = construction / "train"
    repair = read(training / "repair.json")
    require(len(read(training / "first_round_evaluation.json")["cases"]) == 35
            and len(read(training / "repaired_evaluation.json")["cases"]) == 35, "Missing construction traces")
    test = output / "test"
    test.mkdir()
    records = read(prepared / "inference/records.json")
    included = {r["context_id"] for r in records}
    graphs = build(test, versions["refined"], records, {cid: sources[cid] for cid in included})
    missing = sorted(sources.keys() - graphs.keys())
    for cid in missing:
        graphs[cid] = {"context_id": cid, "observations": [], "dimensions": [], "partitions": [], "decompositions": []}
    save(test / "graphs.json", graphs)
    gold = selected_gold(config, datasets)
    mapping_record = read(ROOT / config["typing_config"])["mapping"]
    views = assemble_views(graphs, sources, mapping_record)
    sys.path.insert(0, str(METRIC.parent))
    metric = importlib.import_module("tatqa_metric")
    require(Path(metric.__file__).resolve() == METRIC.resolve(), "Unexpected metric implementation")
    save(output / "manifest.json", {**locked, "model_sha256": model_signature(env),
        "metric_sha256": sha(METRIC), "construction_contexts": len(config["train"]),
        "test_contexts": len(sources), "training_questions": 35, "test_questions": len(questions),
        "graph_digest": digest(graphs), "failed_interpretation_contexts": missing,
        "releases": {name: sha(construction / f"{name}_release.json") for name in versions},
        "arms": list(ARMS), "fibo_contexts": list(views)})
    print("Run all 90 held-out predictions", flush=True)

    def one(job):
        arm, q = job
        cid, question = q["context_id"], q["question"]
        client = ModelClient(env)
        try:
            if arm == "raw_react":
                trace = raw_react(sources[cid], question, client, max_turns=6)
            else:
                version = "first" if arm == "without_iterative_refinement" else "refined"
                trace = six_arm_agent.run(versions[version], functions[version], graphs[cid], sources[cid],
                                          question, client, operations=arm != "without_function_module",
                                          compose=arm not in {"without_composition", "without_function_module"},
                                          fibo=views.get(cid) if arm not in {"without_fibo", "without_function_module"} else None)
        finally:
            client.close()
        return {"arm": arm, "id": q["id"], "stratum": gold[q["id"]]["stratum"], "trace": trace,
                **score(metric, trace, gold[q["id"]])}

    rows = parallel([(arm, q) for q in questions for arm in ARMS], one, workers)
    require(len(rows) == 90 and len({(r["arm"], r["id"]) for r in rows}) == 90, "Incomplete paired predictions")
    write_jsonl(output / "traces.jsonl", rows)
    scores = {}
    for arm in ARMS:
        hits = [r for r in rows if r["arm"] == arm]
        actions = Counter((event.get("action") or {}).get("action", "invalid")
                          for r in hits for event in r["trace"]["events"])
        scores[arm] = {"n": len(hits), "em": sum(r["em"] for r in hits) / len(hits),
                       "f1": sum(r["f1"] for r in hits) / len(hits), "actions": dict(actions),
                       "failures": dict(Counter((r["trace"]["failure"] or {}).get("code", "none") for r in hits))}
    save(output / "report.json", {"results": scores, "patch": repair["patch"], "training": {
         "first": read(training / "first_round_evaluation.json")["strict_correct"],
         "refined": read(training / "repaired_evaluation.json")["strict_correct"], "n": 35},
         "rows": [{k: v for k,v in r.items() if k != "trace"} for r in rows]})
    print(scores, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=CONFIG)
    cli.add_argument("--prepared", type=Path, required=True)
    cli.add_argument("--construction", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--workers", type=int, default=7)
    args = cli.parse_args()
    run(args.config.resolve(), args.prepared.resolve(), args.construction.resolve(), args.output.resolve(), args.workers)
