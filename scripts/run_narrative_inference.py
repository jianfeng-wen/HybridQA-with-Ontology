"""Run the frozen narrative release on original sources or its locked holdout."""
import argparse
from collections import Counter
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import monetary_feedback as money
from fibo_hybridqa import restatement_headers as restatement
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime

from evaluate_monetary_real import summarize_case
from run_feedback_pipeline import formal_graphs, require
from run_pipeline import (ENV, ROOT, adapt_context, digest, evaluate, interpret_sample, load_datasets,
                          prepare_sample, read, route, save, sha, table_digests, write_jsonl)

RELEASE = ROOT / "outputs/narrative_comparability_verified/release.json"
CONFIG = ROOT / "configs/narrative_holdout.json"


def infer(runtime, sources, questions, output, env):
    require(not output.exists() or not any(output.iterdir()), "Choose an empty output directory")
    records = interpret_sample(output, sources, questions)
    base = formal_graphs(output, runtime, records, sources)
    graphs, findings, header_audit = {}, {}, {}
    for cid, graph in base.items():
        graph = money.annotate_graph(graph, sources[cid], runtime.schema)
        graphs[cid], findings[cid], header_audit[cid] = restatement.bind(graph, sources[cid], runtime.schema)
    save(output / "comparability_audit.json", findings)
    if "restatement_headers" in runtime.schema.get("instance_constraints", {}):
        save(output / "restatement_headers.json", header_audit)
    save(output / "graphs.json", graphs)
    function = read(ROOT / runtime.manifest["resources"]["monetary_function"])
    client = ModelClient(env)
    predictions = []
    try:
        for q in questions:
            cid, text = q["context_id"], q["question"]
            name = route(text)
            if name == "scoped_graph_react":
                trace = restatement.run_agent(function, graphs[cid], sources[cid], text, client,
                                              runtime.schema, header_audit[cid])
            else:
                trace = runtime.answer_candidate(graphs[cid], sources[cid], text, client)
                trace["workflow_route"] = name
            predictions.append({"id": q["id"], "trace": trace})
    finally:
        client.close()
    write_jsonl(output / "traces.jsonl", predictions)
    return graphs, predictions


def assess_scope(spec, graph):
    rule = spec.get("forbidden_binding")
    if rule is None:
        return None
    rows = {row["cell_id"]: row for row in graph["observations"]}
    missing = [cell for cell in rule["cells"] if cell not in rows]
    crossed = [cell for cell in rule["cells"] if cell in rows
               and rows[cell].get("reporting_basis", {}).get("paragraph") == rule["paragraph"]]
    return {"forbidden_paragraph": rule["paragraph"], "cells": rule["cells"],
            "missing_observations": missing, "unexpected_bindings": crossed,
            "passed": not missing and not crossed}


def first_failure(row):
    guard = row["scope_control"]
    criteria = row["criteria"]
    if row["passed"]:
        return None
    if row["missing_observations"] or (guard and guard["missing_observations"]):
        return "observation_extraction"
    if guard and guard["unexpected_bindings"]:
        return "binding_outside_source_scope"
    if row["cohort"] in {"comparability_variants", "marked_scope"}:
        if row["missing_verified_currency"]:
            return "currency_extraction"
        if row["missing_verified_basis"]:
            return "reporting_basis_binding"
    if row.get("expected_rejection") and (not criteria["expected_rejection_reason"]
                                          or not criteria["required_citations"]):
        return "grounded_refusal"
    if not row["tool_actions"]:
        return "agent_selection"
    return "answer_or_tool_execution"


def holdout(config_path, requested_release, output, env):
    config = read(config_path)
    release = requested_release or ROOT / config["release"]
    require(not output.exists() or not any(output.iterdir()), "Choose an empty output directory")
    runtime = ScopedEvidenceRuntime(release, env)
    specs = config["inference"]
    development = read(ROOT / config["development_config"])["inference"]
    paths, datasets = load_datasets(specs + development)
    uids = {s["uid"] for s in specs}
    hashes = table_digests(specs, datasets)
    require(not (uids & {s["uid"] for s in development} or hashes & table_digests(development, datasets)),
            "Holdout overlaps development")
    training = runtime.manifest["workflow"]
    require(not (uids & set(training["training_uids"]) or hashes & set(training["training_table_digests"])),
            "Holdout overlaps training")
    sources, questions, references = prepare_sample(specs, datasets)
    manifest = {"release_sha256": sha(release), "config_sha256": sha(config_path),
                "development_config_sha256": sha(ROOT / config["development_config"]),
                "dataset_sha256": {s: sha(p) for s, p in paths.items()}, "source_digest": digest(sources),
                "question_digest": digest(questions), "contexts": len(sources), "questions": len(questions),
                "reused_source_interpretations": False}
    output.mkdir(parents=True, exist_ok=True)
    save(output / "manifest.json", manifest)
    print("Rebuild held-out graphs from original reports", flush=True)
    graphs, predictions = infer(runtime, sources, questions, output / "inference", env)
    baseline = evaluate(predictions, references, sources)
    save(output / "inference/evaluation.json", baseline)
    by_id = {item["id"]: item for spec in specs for item in spec["questions"]}
    traces = {row["id"]: row["trace"] for row in predictions}
    cases = []
    for score in baseline["cases"]:
        cid = score["context_id"]
        spec = by_id[score["id"]]
        row = summarize_case(spec, score, traces[score["id"]], graphs[cid], sources[cid])
        row["scope_control"] = assess_scope(spec, graphs[cid])
        if row["scope_control"] is not None:
            row["passed"] = row["passed"] and row["scope_control"]["passed"]
        row["first_failure"] = first_failure(row)
        cases.append(row)
    cohorts = Counter(row["cohort"] for row in cases)
    scope = [row["scope_control"] for row in cases if row["scope_control"] is not None]
    report = {"cases": cases, "passed": sum(row["passed"] for row in cases), "total": len(cases),
              "cohorts": {k: {"passed": sum(row["passed"] for row in cases if row["cohort"] == k),
                              "total": v} for k, v in cohorts.items()},
              "scope_checks": {"passed": sum(row["passed"] for row in scope), "total": len(scope)},
              "first_failures": dict(Counter(row["first_failure"] for row in cases if row["first_failure"]))}
    require(sha(release) == manifest["release_sha256"], "Release changed during evaluation")
    save(output / "report.json", report)
    print(report["cohorts"], report["scope_checks"], report["first_failures"], flush=True)


def single(release, path, question_texts, output, env):
    runtime = ScopedEvidenceRuntime(release, env)
    raw = read(path)
    source, _, _ = adapt_context({**raw, "questions": []}, "raw")
    questions = [{"id": f"raw:{i}", "context_id": source["context_id"], "question": q}
                 for i, q in enumerate(question_texts, 1)]
    _, predictions = infer(runtime, {source["context_id"]: source}, questions, output, env)
    answers = [{"id": row["id"], "answer": (row["trace"]["execution"] or {}).get("answer"),
                "failure": row["trace"]["failure"],
                "citations": (row["trace"]["execution"] or {}).get("citations", [])} for row in predictions]
    save(output / "answers.json", answers)
    print(f"Saved {len(answers)} results", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--holdout", type=Path)
    mode.add_argument("--input", type=Path, help="One raw TAT-QA-shaped report")
    cli.add_argument("--question", action="append", help="Question for --input; may be repeated")
    cli.add_argument("--release", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    env = dotenv_values(ENV)
    release = args.release.resolve() if args.release else None
    if args.holdout:
        if args.question:
            cli.error("--question is available only with --input")
        holdout(args.holdout.resolve(), release, args.output.resolve(), env)
    else:
        if not args.question or any(not q.strip() for q in args.question):
            cli.error("--input requires a nonempty --question")
        single(release or RELEASE, args.input.resolve(), args.question, args.output.resolve(), env)
