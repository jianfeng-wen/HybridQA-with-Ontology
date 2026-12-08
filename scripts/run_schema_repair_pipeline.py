"""Build, repair, replay and freeze one schema-driven financial workflow."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa.schema_workflow import export_owl
from run_pipeline import (ENV, ROOT, analyze, build_graphs, draft, evaluate, interpret_sample, load_datasets,
                          match, pin, prepare_sample, read, reason, save, sha, table_digests, write_jsonl)


def require(passed, message):
    if not passed:
        raise RuntimeError(message)


def replay(graph, source, function, questions, actions):
    return {q["id"]: basis.execute_basis(function, graph, source, q["question"],
             basis.BasisCall(action="calculate", **actions[q["id"]])) for q in questions}


def schema_repair(schema, graph, controls):
    rows = {r["cell_id"]: r for r in graph["observations"]}
    cells = controls["same_basis_change"]["cells"]
    require(all(c in rows for c in cells), "Schema control operands missing from base graph")
    missing = [c for c in cells if basis.FIELD not in rows[c]]
    require(bool(missing), "Schema diagnosis did not reproduce")
    patch = {"target": "schema", "operation": "add_reporting_basis_constraint",
             "observed_missing_cells": missing, "constraint": deepcopy(basis.SCHEMA_RULE)}
    revised = deepcopy(schema)
    revised["schema_version"] = "task-reporting-basis-v1"
    revised["classes"].append({"name": "ReportingBasis", "description": "Basis on which an observation was reported"})
    revised["object_properties"].append(
        {"name": "hasReportingBasis", "domain": "Observation", "range": "ReportingBasis"})
    revised["instance_constraints"] = {basis.FIELD: patch["constraint"]}
    return revised, patch


def function_repair(function, baseline):
    failure = baseline["mixed_basis_change"]
    require(failure["answer"] and {b["value"] for b in failure["reporting_bases"]} == {"original", "recast"},
            "Function diagnosis did not reproduce a numeric answer across two reporting bases")
    patch = {"target": "functions", "operation": "prepend_operator", "function": function["name"],
             "operator": basis.FUNCTION_RULE, "operations": ["difference", "lookup"],
             "trigger": "numeric_result_on_mixed_reporting_basis",
             "observed_bases": [b["value"] for b in failure["reporting_bases"]]}
    revised = deepcopy(function)
    for operation in patch["operations"]:
        revised["operations"][operation].insert(0, patch["operator"])
    return revised, patch


def graph_summary(graph):
    return dict(Counter(r[basis.FIELD]["status"] for r in graph["observations"] if basis.FIELD in r))


def inference(release, specs, data, directory, env):
    require(not directory.exists() or not any(directory.iterdir()), "Choose an empty inference output")
    runtime = ScopedEvidenceRuntime(release, env)
    seen = runtime.manifest["workflow"]
    require(not ({s["uid"] for s in specs} & set(seen["training_uids"])
                 or table_digests(specs, data) & set(seen["training_table_digests"])),
            "Inference sample overlaps training")
    function = read(ROOT / runtime.manifest["resources"]["basis_function"])
    sources, questions, references = prepare_sample(specs, data)
    save_path = directory / "graphs.json"
    records = interpret_sample(directory, sources, questions)
    base = build_graphs(directory, runtime, records)
    graphs = {cid: basis.bind_reporting_basis(g, sources[cid], runtime.schema) for cid, g in base.items()}
    save(save_path, graphs)
    client = ModelClient(env)
    try:
        predictions = [{"id": q["id"], "trace": basis.run_basis_agent(function, graphs[q["context_id"]],
                          sources[q["context_id"]], q["question"], client)} for q in questions]
    finally:
        client.close()
    write_jsonl(directory / "traces.jsonl", predictions)
    report = evaluate(predictions, references, sources)
    save(directory / "evaluation.json", report)
    save(directory / "inference_manifest.json", {"release_sha256": sha(release), "release_id": runtime.release_id,
                                                  "graphs": {cid: graph_summary(g) for cid, g in graphs.items()}})
    return report


def run(config, data, output, env):
    require(output.is_relative_to(ROOT), "Use an output directory inside the project")
    require(not output.exists() or not any(output.iterdir()), "Choose an empty output directory")
    train_tables = table_digests(config["train"], data)
    require(not (train_tables & table_digests(config["inference"], data)), "Shared training and inference table")
    seed_path = ROOT / config["seed_release"]
    seed_runtime = ScopedEvidenceRuntime(seed_path, env)
    seed = seed_runtime.manifest
    training = output / "training"
    sources, questions, references = prepare_sample(config["train"], data)
    require(len(sources) == 1, "This repair pilot uses one training report")
    print("Training: prepare raw report, draft schema and capture baseline", flush=True)
    records = interpret_sample(training, sources, questions)
    requirements = analyze(config["task"], records, questions, [])
    save(training / "requirements.json", requirements)
    schema, candidates = draft(requirements, records, ROOT / seed["resources"]["fibo_ontology_index"], config["namespace"])
    save(training / "fibo_candidates.json", candidates)
    draft_dir = training / "before"
    draft_dir.mkdir()
    save(draft_dir / "schema.json", schema)
    pin(seed, draft_dir / "release.json", {"schema": draft_dir / "schema.json"})
    builder = ScopedEvidenceRuntime(draft_dir / "release.json", env)
    base = build_graphs(draft_dir, builder, records)
    cid, source = next(iter(sources.items()))
    controls = config["training_replay"]
    original_graph = basis.bind_reporting_basis(base[cid], source, schema)
    schema, schema_patch = schema_repair(schema, original_graph, controls)
    save(training / "schema.json", schema)
    export_owl(schema, training / "task.owl")
    validation = reason(training / "task.owl")
    save(training / "schema_validation.json", validation)
    require(validation["status"] == "passed", "Revised task OWL failed HermiT")

    print("Training: execute repaired schema, diagnose function and replay", flush=True)
    graph = basis.bind_reporting_basis(base[cid], source, schema)
    save(training / "graphs.json", {cid: graph})
    function = basis.compose_basis_function()
    save(draft_dir / "function.json", function)
    before = replay(graph, source, function, questions, controls)
    function, function_patch = function_repair(function, before)
    save(training / "function.json", function)
    after = replay(graph, source, function, questions, controls)
    omitted = int(controls["remove_paragraph_for_control"].removeprefix("p"))
    without_note = deepcopy(source)
    without_note["paragraphs"][omitted]["text"] = ""
    missing = basis.bind_reporting_basis(base[cid], without_note, schema)
    missing_case = next(q for q in questions if q["id"] == "same_basis_change")
    check_missing = replay(missing, without_note, function, [missing_case], controls)["same_basis_change"]
    diagnostics = {"schema_patch": schema_patch, "function_patch": function_patch}
    save(training / "diagnosis.json", diagnostics)
    same = "same_basis_change"
    mixed = "mixed_basis_change"
    expected_evidence = set(references[same]["evidence"])
    gate = {
        "schema_updates_instance_bindings": not graph_summary(original_graph) and graph_summary(graph).get("verified", 0) > 0,
        "note_removal_marks_unverified": graph_summary(missing).get("unverified", 0) > 0,
        "same_basis_retained": match(before[same]["answer"], references[same])
            and match(after[same]["answer"], references[same])
            and expected_evidence <= {e["location"] for e in after[same]["citations"]},
        "mixed_basis_blocked": bool(before[mixed]["answer"])
            and (after[mixed]["failure"] or {}).get("code") == "mixed_reporting_basis",
        "missing_evidence_blocked": (check_missing["failure"] or {}).get("code") == "unverified_reporting_basis",
    }
    save(training / "repair_replay.json", {
        "before": before, "after": after, "missing_note": check_missing,
        "schema_effect": {"before": graph_summary(original_graph), "after": graph_summary(graph),
                          "without_note": graph_summary(missing)}, "gate": gate,
    })
    require(all(gate.values()), "Repair replay failed. Review training/repair_replay.json")
    release = output / "release.json"
    version = {**seed, "version": "schema-reporting-basis-pilot-v1", "workflow": {
        "training_uids": sorted(s["uid"] for s in config["train"]),
        "training_table_digests": sorted(train_tables),
    }}
    resources = {"schema": training / "schema.json", "basis_function": training / "function.json"}
    pin(version, release, resources, [Path(__file__), Path(basis.__file__), ROOT / "scripts/run_pipeline.py",
        *(training / name for name in ("task.owl", "schema_validation.json", "diagnosis.json", "repair_replay.json"))])
    print("Frozen inference: rebuild another report and call repaired function via ReAct", flush=True)
    report = inference(release, config["inference"], data, output / "inference", env)
    summary = {"status": "completed", "release_sha256": sha(release), "repair_gate": gate,
               "inference": {k: v for k, v in report.items() if k != "cases"}}
    save(output / "run.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=ROOT / "configs/schema_repair_pipeline.json")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--release", type=Path, help="Run only frozen inference with a previous release")
    args = cli.parse_args()
    config = read(args.config.resolve())
    output = args.output.resolve()
    env = dotenv_values(ENV)
    if args.release:
        _, data = load_datasets(config["inference"])
        result = inference(args.release.resolve(), config["inference"], data, output, env)
        print({k:v for k,v in result.items() if k != "cases"}, flush=True)
    else:
        _, data = load_datasets(config["train"] + config["inference"])
        run(config, data, output, env)
