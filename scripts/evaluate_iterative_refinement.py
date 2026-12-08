"""Compare a fresh first round with its single Judge-patched descendant."""
import argparse
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from evaluate_monetary_real import read_lines
from run_feedback_pipeline import formal_graphs, predict, require
from run_pipeline import (ENV, ROOT, digest, evaluate, interpret_sample, load_datasets, pin,
                          prepare_sample, read, save, sha, table_digests, write_jsonl)

ARMS = ("first_round", "one_repair")
CONFIG = ROOT / "configs/iterative_refinement_holdout.json"


def freeze_pair(construction, output, env):
    path = construction / "release.json"
    refined = ScopedEvidenceRuntime(path, env)
    training = construction / "training"
    diagnoses = read(training / "diagnosis.json")
    require(diagnoses["status"] == "accepted", "No accepted Judge repair in this construction")
    registry = read(ROOT / refined.manifest["resources"]["workflow_functions"])
    model = registry["reporting_basis"]
    initial = read(training / "baseline_function.json")
    patch = diagnoses["patch"]
    restored = deepcopy(model)
    for operation in patch["affected_operations"]:
        stages = restored["operations"][operation]
        require(stages.pop(0) == patch["operator"], "The repair was not a single inserted operator")
    require(initial == restored, "First round and repaired registries differ beyond the audited patch")
    first = output / "first_round_functions.json"
    save(first, {**registry, "reporting_basis": initial})
    baseline = output / "first_round_release.json"
    pin({**refined.manifest, "version": "integrated-feedback-first-round"},
        baseline, {"workflow_functions": first})
    runtime = ScopedEvidenceRuntime(baseline, env)
    differing = {key for key in refined.manifest["resources"]
                 if refined.manifest["resources"][key] != runtime.manifest["resources"][key]}
    require(differing == {"workflow_functions"}, "Frozen arms differ outside function registry")
    return {"first_round": (runtime, initial), "one_repair": (refined, model)}, {
        "first_round": sha(baseline), "one_repair": sha(path)}


def run_probes(arms, graphs, sources, questions, specs):
    probes = []
    for q in questions:
        spec = specs[q["id"]]
        if "probe_cell" not in spec:
            continue
        call = basis.BasisCall(action="calculate", operation="lookup", cells=[spec["probe_cell"]])
        cid = q["context_id"]
        result = {name: basis.execute_basis(function, graphs[cid], sources[cid], q["question"], call)
                  for name, (_, function) in arms.items()}
        value = result["first_round"]["answer"]
        after = result["one_repair"]
        if "expected_tool_failure" in spec:
            passed = bool(value) and after["answer"] is None and (
                after["failure"] or {}).get("code") == spec["expected_tool_failure"]
        else:
            passed = all(row["answer"] and Decimal(row["answer"]["value"]) == Decimal(spec["answer"])
                         for row in result.values())
        probes.append({"id": q["id"], "cohort": spec["cohort"], "call": call.model_dump(),
                       "results": result, "passed": passed})
    return probes


def metrics(rows, references):
    return {"total": len(rows), "answer_or_refusal_correct": sum(row["answer_correct"] for row in rows),
            "strict_with_evidence": sum(row["answer_correct"] and not row["invalid_citations"]
                                        and not row["missing_evidence"] for row in rows),
            "correct_refusals": sum(row["answer_correct"] and references[row["id"]]["answer"] is None
                                    for row in rows)}


def run(config_path, construction, output, shared_graphs=None):
    require(output.is_relative_to(ROOT) and (not output.exists() or not any(output.iterdir())), "Choose a new project output")
    config = read(config_path)
    train_config = ROOT / config["construction_config"]
    specs = config["inference"]
    files, datasets = load_datasets(specs)
    sources, questions, references = prepare_sample(specs, datasets)
    output.mkdir(parents=True, exist_ok=True)
    env = dotenv_values(ENV)
    arms, releases = freeze_pair(construction, output, env)
    seen = arms["one_repair"][0].manifest["workflow"]
    require(not ({s["uid"] for s in specs} & set(seen["training_uids"])
                 or table_digests(specs, datasets) & set(seen["training_table_digests"])),
            "A held-out table was used in construction")
    manifest = {"config_sha256": sha(config_path), "construction_config_sha256": sha(train_config),
                "releases": releases,
                "dataset_sha256": {split: sha(path) for split, path in files.items()},
                "context_count": len(sources), "question_count": len(questions)}
    save(output / "manifest.json", manifest)
    print("Rebuild the held-out graphs once for both frozen arms", flush=True)
    data = output / "holdout"
    if shared_graphs:
        prior = read(shared_graphs / "manifest.json")
        archived = shared_graphs / "holdout"
        graphs = read(archived / "graphs.json")
        require(all(prior.get(k) == manifest[k] for k in ("config_sha256", "dataset_sha256"))
                and prior["releases"]["one_repair"] == releases["one_repair"]
                and prior["shared_graph_digest"] == digest(graphs)
                and read_lines(archived / "sources.jsonl") == list(sources.values())
                and read_lines(archived / "questions.jsonl") == questions, "Archived graphs do not match this run")
        data.mkdir()
        write_jsonl(data / "sources.jsonl", sources.values())
        write_jsonl(data / "questions.jsonl", questions)
        save(data / "graphs.json", graphs)
        manifest["graph_origin"] = str(shared_graphs)
    else:
        records = interpret_sample(data, sources, questions)
        graphs = formal_graphs(data, arms["first_round"][0], records, sources)
    manifest["shared_graph_digest"] = digest(graphs)
    save(output / "manifest.json", manifest)
    by_id = {q["id"]: q for task in specs for q in task["questions"]}
    print("Compare both versions on the same real questions", flush=True)
    all_traces = {name: [] for name in ARMS}
    for idx, question in enumerate(questions):
        for arm in (ARMS if idx % 2 == 0 else ARMS[::-1]):
            runtime, function = arms[arm]
            all_traces[arm].extend(predict(runtime, function, sources, graphs, [question], env))
    report = {}
    for arm, predictions in all_traces.items():
        write_jsonl(data / f"{arm}_traces.jsonl", predictions)
        scored = evaluate(predictions, references, sources)["cases"]
        for row in scored:
            row["cohort"] = by_id[row["id"]]["cohort"]
        save(data / f"{arm}_evaluation.json", scored)
        counts = Counter(row["cohort"] for row in scored)
        report[arm] = {**metrics(scored, references),
                       "cohorts": {c: metrics([r for r in scored if r["cohort"] == c], references) for c in counts}}
    probes = run_probes(arms, graphs, sources, questions, by_id)
    save(data / "same_call_probes.json", probes)
    summary = {"arms": report, "shared_graph_digest": digest(graphs),
               "same_call_checks": {"passed": sum(row["passed"] for row in probes), "total": len(probes)},
               "diagnosis": read(construction / "training/diagnosis.json"),
               "construction_replay": read(construction / "training/repair_replay.json")["gate"]}
    save(output / "report.json", summary)
    print(report, summary["same_call_checks"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--construction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--shared-graphs-from", type=Path)
    args = parser.parse_args()
    run(args.config.resolve(), args.construction.resolve(), args.output.resolve(),
        args.shared_graphs_from.resolve() if args.shared_graphs_from else None)
