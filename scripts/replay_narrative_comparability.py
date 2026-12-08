"""Replay the real eight-question cohort with source-backed reporting scopes."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import monetary_feedback as money
from fibo_hybridqa import narrative_comparability as narrative
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.schema_workflow import export_owl

from evaluate_monetary_real import read_lines, summarize_case
from run_feedback_pipeline import formal_graphs, require
from run_pipeline import (ENV, ROOT, evaluate, load_datasets, pin, prepare_sample, read, reason, route,
                          save, sha, table_digests, write_jsonl)

CONFIG = ROOT / "configs/monetary_real_evaluation.json"
BASELINE = ROOT / "outputs/monetary_real_evaluation_verified"


def scope_controls(graphs, sources, schema, decisions):
    claims = [decision for events in decisions.values() for decision in events]
    controls = {}
    for kind in narrative.CONTRACT["binding_kinds"]:
        cid, events = next((cid, events) for cid, events in decisions.items()
                           if any(e["binding_kind"] == kind for e in events))
        related = [e for e in events if e["binding_kind"] == kind]
        source = deepcopy(sources[cid])
        for paragraph in {e["paragraph"] for e in related}:
            source["paragraphs"][int(paragraph[1:])]["text"] = ""
        _, removed = narrative.bind(graphs[cid], source, schema)
        controls[f"{kind}_requires_original_paragraph"] = not any(e["binding_kind"] == kind for e in removed)
    for basis in (e for e in claims if e["binding_kind"] == "shared_metric_definition"):
        controls["net_debt_definition_stays_on_metric_row"] = (
            len({narrative.row_key(cell) for cell in basis["cells"]}) == 1
            and bool(basis["scope"]))
    return controls


def run(config_path, baseline, output):
    require(output.is_relative_to(ROOT), "Output must be inside the project")
    require(not output.exists() or not any(output.iterdir()), "Choose an empty output")
    config, frozen = read(config_path), read(baseline / "manifest.json")
    parent = ROOT / config["release"]
    require(frozen["config_sha256"] == sha(config_path) and frozen["release_sha256"] == sha(parent),
            "The baseline and question configuration differ")
    dataset_paths, data = load_datasets(config["inference"])
    require(frozen["dataset_sha256"] == {s: sha(p) for s, p in dataset_paths.items()}, "Corpus changed")
    sources, questions, references = prepare_sample(config["inference"], data)
    previous = baseline / "frozen"
    require(list(sources.values()) == read_lines(previous / "sources.jsonl")
            and questions == read_lines(previous / "questions.jsonl"), "Replay questions or sources changed")
    interpretations = read(previous / "interpretation/summary.json")
    records = [read(previous / "interpretation" / row["file"]) for row in interpretations["results"]]
    require(set(sources) == {row["context_id"] for row in records}, "Baseline interpretations incomplete")
    output.mkdir(parents=True, exist_ok=True)
    env = dotenv_values(ENV)
    runtime = ScopedEvidenceRuntime(parent, env)
    prior = runtime.manifest["workflow"]
    require(not {s["uid"] for s in config["inference"]} & set(prior["training_uids"])
            and not table_digests(config["inference"], data) & set(prior["training_table_digests"]),
            "Replay source overlaps existing training")
    schema = deepcopy(runtime.schema)
    schema["schema_version"] = "task-narrative-comparability-v1"
    schema["instance_constraints"]["narrative_comparability"] = deepcopy(narrative.CONTRACT)
    schema_path = output / "schema.json"
    save(schema_path, schema)
    export_owl(schema, output / "task.owl")
    validation = reason(output / "task.owl")
    save(output / "schema_validation.json", validation)
    require(validation["status"] == "passed", "Task OWL validation failed")
    seed = {**runtime.manifest, "version": "narrative-comparability-v1"}
    candidate = output / "candidate_release.json"
    pin(seed, candidate, {"schema": schema_path}, [Path(narrative.__file__), Path(__file__), config_path])
    runtime = ScopedEvidenceRuntime(candidate, env)
    function = read(ROOT / runtime.manifest["resources"]["monetary_function"])
    manifest = {"parent_release_sha256": sha(parent), "config_sha256": sha(config_path),
                "baseline_report_sha256": sha(baseline / "report.json"),
                "reused_interpretation_hashes": {row["context_id"]: sha(previous / "interpretation" / row["file"])
                                                 for row in interpretations["results"]}}
    save(output / "manifest.json", manifest)
    frozen_output = output / "replay"
    frozen_output.mkdir()
    write_jsonl(frozen_output / "sources.jsonl", sources.values())
    write_jsonl(frozen_output / "questions.jsonl", questions)
    graph_base = formal_graphs(frozen_output, runtime, records, sources)
    graphs, decisions = {}, {}
    for cid, graph in graph_base.items():
        enriched = money.annotate_graph(graph, sources[cid], runtime.schema)
        graphs[cid], decisions[cid] = narrative.bind(enriched, sources[cid], runtime.schema)
    controls = scope_controls(graph_base, sources, runtime.schema, decisions)
    require(all(controls.values()) and len(controls) == 3, "Narrative binding scope controls failed")
    save(frozen_output / "comparability_audit.json", decisions)
    save(frozen_output / "graphs.json", graphs)

    print("Replay ReAct on the same eight questions", flush=True)
    predictions = []
    client = ModelClient(env)
    try:
        for q in questions:
            cid, question = q["context_id"], q["question"]
            name = route(question)
            if name == "scoped_graph_react":
                trace = narrative.run_agent(function, graphs[cid], sources[cid], question, client, runtime.schema)
            else:
                trace = runtime.answer_candidate(graphs[cid], sources[cid], question, client)
                trace["workflow_route"] = name
            predictions.append({"id": q["id"], "trace": trace})
    finally:
        client.close()
    write_jsonl(frozen_output / "traces.jsonl", predictions)
    scores = evaluate(predictions, references, sources)
    save(frozen_output / "evaluation.json", scores)
    by_id = {q["id"]: q for report in config["inference"] for q in report["questions"]}
    traces = {row["id"]: row["trace"] for row in predictions}
    reviewed = []
    for score in scores["cases"]:
        cid = score["context_id"]
        reviewed.append(summarize_case(by_id[score["id"]], score, traces[score["id"]], graphs[cid], sources[cid]))
    old = {r["id"]: r for r in read(baseline / "report.json")["cases"]}
    for row in reviewed:
        row["baseline_passed"] = old[row["id"]]["passed"]
    cohorts = {c: {"before": sum(r["baseline_passed"] for r in reviewed if r["cohort"] == c),
                   "after": sum(r["passed"] for r in reviewed if r["cohort"] == c), "total": total}
               for c, total in Counter(r["cohort"] for r in reviewed).items()}
    gates = {"all_supported_differences": cohorts["comparable_explicit_currency"]["after"] == 2,
             "both_refusals_cited_and_typed": cohorts["rejection"]["after"] == 2,
             "no_previous_pass_regressed": all(row["passed"] for row in reviewed if row["baseline_passed"]),
             **controls}
    report = {"cases": reviewed, "cohorts": cohorts, "before": sum(row["baseline_passed"] for row in reviewed),
              "after": sum(row["passed"] for row in reviewed), "total": len(reviewed), "gate": gates}
    save(output / "report.json", report)
    print(cohorts, gates, flush=True)
    require(all(gates.values()), "Narrative changes did not meet the replay acceptance criteria")
    pin(seed, output / "release.json", {"schema": schema_path},
        [Path(narrative.__file__), Path(__file__), config_path, output / "manifest.json",
         output / "task.owl", output / "schema_validation.json", output / "report.json"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.config.resolve(), args.baseline.resolve(), args.output.resolve())
