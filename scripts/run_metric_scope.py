"""Replay a Schema-guided metric scope and apply it to original TAT-QA reports."""
import argparse
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import metric_scope as metric
from fibo_hybridqa import monetary_feedback as money
from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa import restatement_headers as headers
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.schema_workflow import export_owl

from evaluate_monetary_real import read_lines
from run_feedback_pipeline import formal_graphs, require
from run_pipeline import (ENV, ROOT, adapt_context, evaluate, interpret_sample, load_datasets, pin,
                          prepare_sample, read, reason, route, save, sha, table_digests, write_jsonl)

CONFIG = ROOT / "configs/metric_scope_revision.json"
LATEST = ROOT / "outputs/metric_scope_release/release.json"


def infer(runtime, sources, questions, output, env):
    require(not output.exists() or not any(output.iterdir()), "Choose a new inference directory")
    records = interpret_sample(output, sources, questions)
    built = formal_graphs(output, runtime, records, sources)
    graphs, scopes, audits = {}, {}, {}
    for cid, graph in built.items():
        source = sources[cid]
        graph = money.annotate_graph(graph, source, runtime.schema)
        graph, _, scopes[cid] = headers.bind(graph, source, runtime.schema)
        graphs[cid], audits[cid] = metric.bind(graph, source, runtime.schema)
    save(output / "graphs.json", graphs)
    save(output / "metric_scope_audit.json", audits)
    function = read(ROOT / runtime.manifest["resources"]["monetary_function"])
    client = ModelClient(env)
    predictions = []
    try:
        for q in questions:
            cid, text = q["context_id"], q["question"]
            name = route(text)
            if name == "scoped_graph_react":
                trace = metric.run_agent(function, graphs[cid], sources[cid], text, client, runtime.schema, scopes[cid])
            else:
                trace = runtime.answer_candidate(graphs[cid], sources[cid], text, client)
                trace["workflow_route"] = name
            predictions.append({"id": q["id"], "trace": trace})
    finally:
        client.close()
    write_jsonl(output / "traces.jsonl", predictions)
    return predictions, audits


def controls(graph, source, spec, old_schema, schema, function):
    q = spec["question"]
    cells = spec["operands"]
    call = basis.BasisCall(action="calculate", operation="difference", cells=cells)
    unchanged, off_audit = metric.bind(graph, source, old_schema)
    before = money.execute(function, unchanged, source, q, call, old_schema)
    enhanced, audits = metric.bind(graph, source, schema)
    after = money.execute(function, headers.tool_view(enhanced), source, q, call, schema)
    require(len(audits) == 1, "Expected one verified metric pair")
    notes = deepcopy(source)
    proof = audits[0]["paragraph"]
    notes["paragraphs"][int(proof[1:])]["text"] = ""
    withheld, without = metric.bind(graph, notes, schema)
    refusal = metric.missing_scope(withheld, notes, q, schema)
    gate = {
        "before_missing_scope": not off_audit and unchanged == graph
            and (before["failure"] or {}).get("code") == "unverified_reporting_basis",
        "on_returns_amount_with_sources": bool(after["answer"])
            and Decimal(after["answer"]["value"]) == Decimal(spec["answer"])
            and {proof, *spec["evidence"]} <= {c["location"] for c in after["citations"]},
        "binding_does_not_cross_rows": set(audits[0]["cells"]) == set(cells)
            and all(row == base for row, base in zip(enhanced["observations"], graph["observations"], strict=True)
                    if row["cell_id"] not in cells),
        "evidence_removal_rejects_without_dropping_amounts": not without
            and withheld["observations"] == graph["observations"] and bool(refusal)
            and refusal["failure"]["cause"]["code"] == "metric_scope_unverified"
            and set(cells) <= {c["location"] for c in refusal["execution"]["citations"]},
    }
    return {"gate": gate, "off": before, "on": after, "without_source": refusal, "audit": audits}


def run(config_path, output, env):
    require(output.is_relative_to(ROOT) and (not output.exists() or not any(output.iterdir())), "Choose a new project output")
    config = read(config_path)
    parent = ROOT / config["parent_release"]
    parent_runtime = ScopedEvidenceRuntime(parent, env)
    old_schema = parent_runtime.schema
    schema = deepcopy(old_schema)
    schema["schema_version"] = "task-narrative-metric-scope-v1"
    schema["instance_constraints"]["narrative_metric_scope"] = deepcopy(metric.CONTRACT)
    function = read(ROOT / parent_runtime.manifest["resources"]["monetary_function"])
    dev_config = ROOT / config["base_config"]
    specs = read(dev_config)["inference"]
    baserun = ROOT / config["base_snapshot"]
    previous = read(baserun / "manifest.json")
    require(previous["config_sha256"] == sha(dev_config), "Development configuration differs from archived graphs")
    dev_context = next(s for s in specs if any(q["id"] == config["development_case"] for q in s["questions"]))
    dev = next(q for q in dev_context["questions"] if q["id"] == config["development_case"])
    dev_id = f"{dev_context['split']}:{dev_context['uid']}"
    base = baserun / "inference"
    source = next(x for x in read_lines(base / "sources.jsonl") if x["context_id"] == dev_id)
    graph = read(base / "graphs.json")[dev_id]
    output.mkdir(parents=True, exist_ok=True)
    comparison = controls(graph, source, dev, old_schema, schema, function)
    save(output / "scope_controls.json", comparison)
    require(all(comparison["gate"].values()), "Metric scope control failed")
    schema_path = output / "schema.json"
    save(schema_path, schema)
    export_owl(schema, output / "task.owl")
    validation = reason(output / "task.owl")
    save(output / "schema_validation.json", validation)
    require(validation["status"] == "passed", "Task OWL not consistent")

    outside = config["outside"]
    paths, raw = load_datasets([*specs, outside])
    require(outside["uid"] not in {s["uid"] for s in specs}
            and not (table_digests([outside], raw) & table_digests(specs, raw)),
            "Outside report shares development table or UID")
    raw_spec = [{**dev_context, "questions": [dev]}, outside]
    sources, questions, references = prepare_sample(raw_spec, raw)
    seed = {**parent_runtime.manifest, "version": "narrative-metric-scope-v1"}
    tracked = [Path(__file__), Path(metric.__file__), config_path]
    candidate_path = output / "candidate_release.json"
    pin(seed, candidate_path, {"schema": schema_path}, tracked)
    runtime = ScopedEvidenceRuntime(candidate_path, env)
    print("Rebuild both reports and run the verified scope path", flush=True)
    raw_out = output / "raw_replay"
    traces, audits = infer(runtime, sources, questions, raw_out, env)
    result = evaluate(traces, references, sources)
    save(raw_out / "evaluation.json", result)
    outside_id = f"{outside['split']}:{outside['uid']}"
    scoped = audits[outside_id]
    graph = read(raw_out / "graphs.json")[outside_id]
    claim_links_contained = all(
        row["cell_id"] in claim["cells"] and set(link["cell_ids"]) <= set(claim["cells"])
        for claim in scoped for row in graph["observations"] for link in row.get("text_links", [])
        if link["evidence"]["source"] == claim["paragraph"] and link["relation"] in {"footnote", "scope", "policy"})
    case_ids = {item["id"] for item in outside["questions"]}
    gate = {"fixed_input_controls_passed": all(comparison["gate"].values()),
            "all_raw_questions_correct_and_cited": len(result["cases"]) == 3 and all(
                q["answer_correct"] and not q["invalid_citations"] and not q["missing_evidence"] for q in result["cases"]),
            "outside_restatement_limited_to_one_metric_and_one_year": len(scoped) == 1
                and scoped[0]["binding_kind"] == "named_metric_restatement" and scoped[0]["years"] == [2018],
            "extracted_scope_links_respect_verified_row": claim_links_contained,
            "outside_questions_present": case_ids <= {q["id"] for q in result["cases"]}}
    report = {"gate": gate, "raw_cases": result["cases"], "outside_scope": scoped, "parent_release_sha256": sha(parent),
              "dataset_sha256": {name: sha(path) for name, path in paths.items()}}
    save(output / "report.json", report)
    print(gate, flush=True)
    require(all(gate.values()), "Raw-source validation failed")
    pin(seed, output / "release.json", {"schema": schema_path}, [*tracked, output / "scope_controls.json",
        output / "schema_validation.json", output / "report.json", output / "task.owl"])


def single(release, raw_path, text, output, env):
    runtime = ScopedEvidenceRuntime(release, env)
    source, _, _ = adapt_context({**read(raw_path), "questions": []}, "raw")
    queries = [{"id": f"raw:{i}", "context_id": source["context_id"], "question": q} for i, q in enumerate(text, 1)]
    results, _ = infer(runtime, {source["context_id"]: source}, queries, output, env)
    save(output / "answers.json", [{"id": row["id"], "result": row["trace"]["execution"],
                                    "failure": row["trace"]["failure"]} for row in results])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=CONFIG)
    cli.add_argument("--release", type=Path, default=LATEST)
    cli.add_argument("--input", type=Path)
    cli.add_argument("--question", action="append")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    env = dotenv_values(ENV)
    if args.input:
        if not args.question or any(not q.strip() for q in args.question):
            cli.error("--input requires at least one nonempty --question")
        single(args.release.resolve(), args.input.resolve(), args.question, args.output.resolve(), env)
    else:
        if args.question:
            cli.error("--question requires --input")
        run(args.config.resolve(), args.output.resolve(), env)
