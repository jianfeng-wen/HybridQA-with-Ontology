"""Extend the frozen feedback workflow with a bounded monetary-unit repair."""
import argparse
import json
from copy import deepcopy
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import monetary_feedback as money
from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.schema_workflow import export_owl
from fibo_hybridqa.semantic_linking import payload
from fibo_hybridqa.table_interpretation import build_record, compact, validate

from run_feedback_pipeline import formal_graphs, require
from run_pipeline import (ENV, ROOT, adapt_context, digest, evaluate, interpret_sample, load_datasets,
                          pin, prepare_sample, read, reason, route, save, sha, table_digests, write_jsonl)

QUESTION = "What was the change in revenue as previously reported from 2017 to 2018?"
ACTION = basis.BasisCall(action="calculate", operation="difference", cells=["r2c1", "r5c1"])


def fixture(control, schema):
    h18, h17 = control["headers"]
    a18, a17 = control["amounts"]
    raw = {"table": {"uid": control["id"], "table": [
        ["2018", "As Previously Reported", "Adjustments", "As Recast"],
        ["Unit", h18, "", ""], ["Revenue", a18, "", ""],
        ["2017", "As Previously Reported", "Adjustments", "As Recast"],
        ["Unit", h17, "", ""], ["Revenue", a17, "", ""],
    ]}, "paragraphs": [], "questions": []}
    source, _, _ = adapt_context(raw, "unit_control")
    loc, candidates = compact(source)

    def dimension(key, kind, label, evidence, scale=None):
        return {"id": key, "kind": kind, "label": label,
                "evidence": [{"source": c, "quote": loc[c]["text"]} for c in evidence],
                "unit_kind": "money" if kind == "unit" else None, "scale": scale}

    dims = [dimension("revenue", "metric", "Revenue", ["r2c0", "r5c0"]),
            dimension("period18", "period", "2018", ["r0c0"]),
            dimension("period17", "period", "2017", ["r3c0"])]
    unit_ids = {}
    for index, (header, scale) in enumerate(zip(control["headers"], control["multipliers"], strict=True)):
        if header not in unit_ids:
            key = f"unit{index}"
            unit_ids[header] = key
            anchors = [cell for cell in ("r1c1", "r4c1") if loc[cell]["text"] == header]
            dims.append(dimension(key, "unit", header, anchors, scale))
    bindings = {"r2c1": ["revenue", "period18", unit_ids[h18]], "r5c1": ["revenue", "period17", unit_ids[h17]],
                "r0c0": ["period18"], "r3c0": ["period17"]}
    interpreted = validate({"dimensions": dims, "text_links": [], "cells": [
        {"cell_id": c, "classification": "observation" if c in ACTION.cells else "header",
         "dimension_ids": bindings[c], "reason": "Controlled source-local fixture"} for c in candidates]}, source)
    rows, report, _ = build_record({"source": source, "context_id": source["context_id"],
                                     "source_sha256": digest(payload(source)), "interpretation": interpreted}, schema)
    base = {"context_id": source["context_id"], "dimensions": dims, "observations": rows,
            "partitions": report["partitions"], "decompositions": report["decompositions"]}
    extraction = money.feedback.extract_basis(source, schema)
    bound = money.feedback.bind_basis(base, source, extraction)
    require(len(bound["observations"]) == 2, f"Fixture failed to build: {control['id']}")
    return source, money.annotate_graph(bound, source, schema)


def run_controls(controls, function, schema, directory):
    cases = {c["id"]: fixture(c, schema) for c in controls}
    save(directory / "control_sources.json", {k: v[0] for k, v in cases.items()})
    save(directory / "control_graphs.json", {k: v[1] for k, v in cases.items()})
    runs = [{"id": cid, "action": ACTION.model_dump(),
             "before": money.execute(function, graph, source, QUESTION, ACTION, schema)}
            for cid, (source, graph) in cases.items()]
    patch = money.judge(runs)
    require(patch, "No numeric difference on unverified currencies was observed")
    revised = money.apply(function, patch)
    for case, control in zip(runs, controls, strict=True):
        source, graph = cases[case["id"]]
        result = money.execute(revised, graph, source, QUESTION, ACTION, schema)
        case["after"] = result
        if control.get("expected_value"):
            case["passed"] = (result["answer"] or {}).get("value") == control["expected_value"]
        else:
            case["passed"] = ((result["failure"] or {}).get("code") == control["expected_rejection"]
                              and result["answer"] is None)
        case["passed"] &= {"r1c1", "r4c1", *ACTION.cells} <= {c["location"] for c in result["citations"]}
    return revised, patch, runs


def regress(previous, function, schema):
    training = previous / "training"
    source_map = {s["context_id"]: s for s in map(json.loads, (training / "sources.jsonl").read_text(encoding="utf-8").splitlines())}
    graphs = read(training / "graphs.json")
    result = []
    for row in map(json.loads, (training / "baseline_traces.jsonl").read_text(encoding="utf-8").splitlines()):
        trace = row["trace"]
        if trace["workflow_route"] != "reporting_basis_react":
            continue
        cid = trace["context_id"]
        source = source_map[cid]
        graph = money.annotate_graph(graphs[cid], source, schema)
        calc, = [e["action"] for e in trace["events"] if (e.get("action") or {}).get("action") == "calculate"
                 and (e.get("observation") or {}).get("answer")]
        executed = money.execute(function, graph, source, trace["question"], basis.BasisCall.model_validate(calc), schema)
        expected = {"same_basis_change": "unverified_currency", "mixed_basis_change": "mixed_reporting_basis"}[row["id"]]
        result.append({"id": row["id"], "expected": expected, "action": calc, "result": executed,
                       "passed": (executed["failure"] or {}).get("code") == expected
                       and "p4" in {c["location"] for c in executed["citations"]}})
    require(len(result) == 2, "Missing archived reporting-basis controls")
    return result


def infer(release, specs, data, directory, env):
    runtime = ScopedEvidenceRuntime(release, env)
    previous = runtime.manifest["workflow"]
    require(not ({s["uid"] for s in specs} & set(previous["training_uids"])
                 or table_digests(specs, data) & set(previous["training_table_digests"])),
            "Inference sample overlaps earlier training")
    function = read(ROOT / runtime.manifest["resources"]["monetary_function"])
    sources, questions, references = prepare_sample(specs, data)
    records = interpret_sample(directory, sources, questions)
    base = formal_graphs(directory, runtime, records, sources)
    graphs = {cid: money.annotate_graph(graph, sources[cid], runtime.schema) for cid, graph in base.items()}
    save(directory / "graphs.json", graphs)
    client = ModelClient(env)
    predictions = []
    try:
        for q in questions:
            cid, question = q["context_id"], q["question"]
            name = route(question)
            if name == "scoped_graph_react":
                trace = money.run_agent(function, graphs[cid], sources[cid], question, client, runtime.schema)
            else:
                trace = runtime.answer_candidate(graphs[cid], sources[cid], question, client)
                trace["workflow_route"] = name
            predictions.append({"id": q["id"], "trace": trace})
    finally:
        client.close()
    write_jsonl(directory / "traces.jsonl", predictions)
    report = evaluate(predictions, references, sources)
    save(directory / "evaluation.json", report)
    return report


def run(config_path, output, release_path, env):
    require(not output.exists() or not any(output.iterdir()), "Choose an empty output directory")
    config = read(config_path)
    samples = read(ROOT / config["sample_config"])
    _, data = load_datasets(samples["inference"])
    if release_path:
        return infer(release_path, samples["inference"], data, output, env)
    require(output.is_relative_to(ROOT), "Training output must be inside the project")
    runtime = ScopedEvidenceRuntime(ROOT / config["parent_release"], env)
    schema = deepcopy(runtime.schema)
    schema["schema_version"] = "task-reporting-basis-and-monetary-v1"
    schema["instance_constraints"][money.FIELD] = deepcopy(money.CONTRACT)
    schema["data_properties"].extend([
        {"name": "verifiedCurrencyCode", "domain": "Observation", "datatype": "string"},
        {"name": "verifiedUnitMultiplier", "domain": "Observation", "datatype": "decimal"},
    ])
    training = output / "training"
    training.mkdir(parents=True)
    save(training / "schema.json", schema)
    export_owl(schema, training / "task.owl")
    validated = reason(training / "task.owl")
    save(training / "schema_validation.json", validated)
    require(validated["status"] == "passed", "Revised task OWL failed HermiT")
    parent = read(ROOT / runtime.manifest["resources"]["workflow_functions"])["reporting_basis"]
    print("Run unit controls and derive a second function repair", flush=True)
    function, patch, unit_replays = run_controls(config["unit_controls"], parent, schema, training)
    old_replays = regress(ROOT / config["previous_run"], function, schema)
    save(training / "diagnosis.json", {"status": "proposed", "patch": patch})
    gate = {"unit_controls": all(r["passed"] for r in unit_replays),
            "reporting_basis_replay": all(r["passed"] for r in old_replays)}
    save(training / "repair_replay.json", {"unit_controls": unit_replays, "reporting_basis": old_replays, "gate": gate})
    require(all(gate.values()), "Unit repair did not pass replay")
    save(training / "diagnosis.json", {"status": "accepted", "patch": patch})
    save(training / "function.json", function)
    release = output / "release.json"
    pin({**runtime.manifest, "version": "monetary-feedback-v1"}, release,
        {"schema": training / "schema.json", "monetary_function": training / "function.json"},
        [config_path, Path(__file__), Path(money.__file__), training / "task.owl", training / "diagnosis.json",
         training / "control_sources.json", training / "control_graphs.json", training / "repair_replay.json"])
    print("Run frozen ReAct over a separately rebuilt original report", flush=True)
    report = infer(release, samples["inference"], data, output / "inference", env)
    summary = {"status": "completed", "repair_gate": gate, "release_sha256": sha(release),
               "inference": {k: v for k, v in report.items() if k != "cases"}}
    save(output / "run.json", summary)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=ROOT / "configs/monetary_feedback.json")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--release", type=Path)
    args = cli.parse_args()
    report = run(args.config.resolve(), args.output.resolve(), args.release.resolve() if args.release else None,
                 dotenv_values(ENV))
    print({k: v for k, v in report.items() if k != "cases"}, flush=True)

