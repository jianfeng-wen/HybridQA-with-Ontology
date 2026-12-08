"""Run the integrated Schema, ReAct, Judge, repair and frozen inference workflow."""
import argparse
from copy import deepcopy
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import feedback_workflow as feedback
from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.schema_workflow import export_owl

from run_pipeline import (ENV, ROOT, analyze, build_graphs, compose, draft, evaluate, interpret_sample, load_datasets,
                          pin, prepare_sample, read, reason, route, save, sha, table_digests, write_jsonl)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def draft_reporting_schema(schema, questions):
    if any(route(q["question"]) == "scoped_graph_react" for q in questions):
        schema["classes"].append({"name": "ReportingBasis", "description": "Basis on which a value was reported"})
        schema["object_properties"].append({"name": "hasReportingBasis", "domain": "Observation",
                                            "range": "ReportingBasis"})
        schema["instance_constraints"] = {basis.FIELD: deepcopy(basis.SCHEMA_RULE)}
    return schema


def formal_graphs(directory, builder, records, sources):
    extracted = {cid: feedback.extract_basis(source, builder.schema) for cid, source in sources.items()}
    save(directory / "formal_extraction.json", extracted)
    base = build_graphs(directory, builder, records)
    graphs = {cid: feedback.bind_basis(graph, sources[cid], extracted[cid]) for cid, graph in base.items()}
    errors = {cid: feedback.check_basis(graph, sources[cid], extracted[cid]) for cid, graph in graphs.items()}
    bindings = {cid: sum(basis.FIELD in row for row in graph["observations"]) for cid, graph in graphs.items()}
    save(directory / "basis_validation.json", {"issues": errors, "bound_observations": bindings})
    require(not any(errors.values()), "Formal reporting-basis binding failed")
    save(directory / "graphs.json", graphs)
    return graphs


def predict(runtime, function, sources, graphs, questions, env):
    client = ModelClient(env)
    try:
        result = []
        for q in questions:
            cid = q["context_id"]
            question = q["question"]
            name = route(question)
            if name == "scoped_graph_react":
                trace = feedback.run_basis_agent(function, graphs[cid], sources[cid], question, client)
            else:
                trace = runtime.answer_candidate(graphs[cid], sources[cid], question, client)
                trace["workflow_route"] = name
            result.append({"id": q["id"], "trace": trace})
        return result
    finally:
        client.close()


def measure(directory, name, runtime, function, sources, graphs, questions, references, env):
    predictions = predict(runtime, function, sources, graphs, questions, env)
    write_jsonl(directory / f"{name}_traces.jsonl", predictions)
    score = evaluate(predictions, references, sources)
    save(directory / f"{name}_evaluation.json", score)
    return predictions, score


def replay_calls(before, revised, sources, graphs):
    rows = []
    for prediction in before:
        trace = prediction["trace"]
        if trace["workflow_route"] != "reporting_basis_react":
            continue
        cid = trace["context_id"]
        for index, event in enumerate(trace["events"]):
            action, observation = event.get("action"), event.get("observation") or {}
            if not action or action["action"] != "calculate" or not observation.get("answer"):
                continue
            replay = basis.execute_basis(revised, graphs[cid], sources[cid], trace["question"],
                                         basis.BasisCall.model_validate(action))
            rows.append({"case_id": prediction["id"], "event_index": index, "action": action,
                         "before_answer": observation["answer"], "after_answer": replay["answer"],
                         "after_failure": replay["failure"], "after_citations": replay["citations"]})
    return rows


def inference(release, specs, data, directory, env):
    require(not directory.exists() or not any(directory.iterdir()), "Choose an empty inference output")
    runtime = ScopedEvidenceRuntime(release, env)
    seen = runtime.manifest["workflow"]
    require(not ({s["uid"] for s in specs} & set(seen["training_uids"])
                 or table_digests(specs, data) & set(seen["training_table_digests"])),
            "Inference sample overlaps training")
    package = read(ROOT / runtime.manifest["resources"]["workflow_functions"])
    sources, questions, references = prepare_sample(specs, data)
    records = interpret_sample(directory, sources, questions)
    graphs = formal_graphs(directory, runtime, records, sources)
    _, report = measure(directory, "frozen", runtime, package["reporting_basis"], sources, graphs,
                        questions, references, env)
    save(directory / "inference_manifest.json", {"release_id": runtime.release_id, "release_sha256": sha(release)})
    return report


def train(config, config_path, data, output, env):
    require(output.is_relative_to(ROOT) and (not output.exists() or not any(output.iterdir())),
            "Choose an empty output directory inside the project")
    table_ids = {s["uid"] for s in config["train"]}
    table_hashes = table_digests(config["train"], data)
    require(not (table_ids & {s["uid"] for s in config["inference"]}
                 or table_hashes & table_digests(config["inference"], data)), "Overlapping samples")
    seed_runtime = ScopedEvidenceRuntime(ROOT / config["seed_release"], env)
    seed = seed_runtime.manifest
    training = output / "training"
    sources, questions, references = prepare_sample(config["train"], data)
    print("Explore training sources and draft task Schema", flush=True)
    records = interpret_sample(training, sources, questions)
    requirements = analyze(config["task"], records, questions, [])
    save(training / "requirements.json", requirements)
    schema, candidates = draft(requirements, records, ROOT / seed["resources"]["fibo_ontology_index"], config["namespace"])
    schema = draft_reporting_schema(schema, questions)
    save(training / "fibo_candidates.json", candidates)
    save(training / "schema.json", schema)
    export_owl(schema, training / "task.owl")
    validation = reason(training / "task.owl")
    save(training / "schema_validation.json", validation)
    require(validation["status"] == "passed", "Task OWL did not pass HermiT")
    paths = {"schema": training / "schema.json"}
    pin(seed, training / "construction_release.json", paths)
    builder = ScopedEvidenceRuntime(training / "construction_release.json", env)
    graphs = formal_graphs(training, builder, records, sources)
    catalog = compose(builder, graphs)
    require(catalog["validated"], "Base lookup probe failed")
    function = basis.compose_basis_function()
    save(training / "baseline_function.json", function)

    print("Run live baseline ReAct and diagnose actual tool observations", flush=True)
    before, before_score = measure(training, "baseline", builder, function, sources, graphs, questions, references, env)
    patch = feedback.judge_function(before)
    save(training / "diagnosis.json", {"patch": patch, "status": "proposed" if patch else "no_reproduced_function_fault"})
    require(patch, "No mixed-basis numeric return observed. No function patch was generated.")
    revised = feedback.apply_function_patch(function, patch)
    replays = replay_calls(before, revised, sources, graphs)
    trigger = patch["trigger"]
    failed_replay, = (r for r in replays if (r["case_id"], r["event_index"]) ==
                      (trigger["case_id"], trigger["event_index"]))
    save(training / "functions.json", {**catalog, "reporting_basis": revised})
    print("Run repaired ReAct and replay the original tool actions", flush=True)
    _, after_score = measure(training, "repaired", builder, revised, sources, graphs, questions, references, env)
    before_good = {r["id"] for r in before_score["cases"] if r["answer_correct"] and r["answer"]
                   and not r["missing_evidence"] and not r["invalid_citations"]}
    after_good = {r["id"] for r in after_score["cases"] if r["answer_correct"] and r["answer"]
                  and not r["missing_evidence"] and not r["invalid_citations"]}
    repaired_case, = (r for r in after_score["cases"] if r["id"] == trigger["case_id"])
    gate = {
        "actual_call_rejected": (failed_replay["after_failure"] or {}).get("code") == "mixed_reporting_basis",
        "repaired_agent_abstains": repaired_case["answer"] is None
            and (repaired_case["failure"] or {}).get("cause", {}).get("code") == "mixed_reporting_basis",
        "no_correct_case_regressed": before_good <= after_good,
        "same_basis_call_replayed": any(r["case_id"] in before_good and r["after_answer"] == r["before_answer"]
                                       for r in replays),
        "all_positive_cases_answered_with_evidence": {k for k, ref in references.items() if ref["answer"] is not None}
                                                     <= after_good,
    }
    save(training / "repair_replay.json", {"calls": replays, "gate": gate})
    require(all(gate.values()), "The repaired release did not pass validation")
    save(training / "diagnosis.json", {"patch": patch, "status": "accepted"})
    release = output / "release.json"
    paths["workflow_functions"] = training / "functions.json"
    version = {**seed, "version": "integrated-feedback-pipeline-v1", "workflow": {
        "training_uids": sorted(table_ids), "training_table_digests": sorted(table_hashes)}}
    pin(version, release, paths, [config_path, Path(__file__), Path(basis.__file__), Path(feedback.__file__),
                                 ROOT / "scripts/run_pipeline.py", *(training / f for f in (
                                     "task.owl", "schema_validation.json", "formal_extraction.json", "diagnosis.json",
                                     "baseline_traces.jsonl", "repaired_traces.jsonl", "repair_replay.json"))])
    print("Rebuild a separate report using the frozen extraction and repaired function", flush=True)
    report = inference(release, config["inference"], data, output / "inference", env)
    summary = {"status": "completed", "repair_gate": gate, "release_sha256": sha(release),
               "training_before": before_score["correct_with_evidence"],
               "training_after": after_score["correct_with_evidence"],
               "inference": {k: v for k, v in report.items() if k != "cases"}}
    save(output / "run.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/feedback_pipeline.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release", type=Path)
    args = parser.parse_args()
    config_path = args.config.resolve()
    config = read(config_path)
    env = dotenv_values(ENV)
    if args.release:
        _, records = load_datasets(config["inference"])
        report = inference(args.release.resolve(), config["inference"], records, args.output.resolve(), env)
        print({k: v for k, v in report.items() if k != "cases"}, flush=True)
    else:
        _, records = load_datasets(config["train"] + config["inference"])
        train(config, config_path, records, args.output.resolve(), env)

