"""Evaluate a fixed monetary release on source-reviewed, unmodified TAT-QA reports."""
import argparse
from collections import Counter
import json
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa.table_interpretation import compact
from run_monetary_feedback import infer, require
from run_pipeline import ENV, ROOT, load_datasets, read, save, sha


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def summarize_case(spec, score, trace, graph, source):
    by_cell = {r["cell_id"]: r for r in graph["observations"]}
    locations, _ = compact(source)
    expected_operands = spec["operands"]
    operands = {}
    for cell in expected_operands:
        row = by_cell.get(cell)
        operands[cell] = None if row is None else {
            k: row.get(k) for k in ("raw_value", "normalized_value", "currency", "monetary_unit", "reporting_basis")
        }
    unit_positions = spec["unit_evidence"]
    basis_positions = spec["basis_evidence"]
    actions = []
    for event in trace["events"]:
        obs = event.get("observation") or {}
        actions.append({"action": event.get("action"), "tool_failure": obs.get("failure"),
                        "returned_amount": (obs.get("answer") or {}).get("value")})
    answer = score["answer"] or {}
    failure = score["failure"] or {}
    exact_currency = spec.get("currency") is None or answer.get("currency") == spec["currency"]
    exact_refusal = spec.get("expected_reason") is None or failure.get("cause", {}).get("code") == spec["expected_reason"]
    cited = set(score["valid_evidence"])
    criteria = {"reference_answer_or_abstention": score["answer_correct"], "expected_currency": exact_currency,
                "expected_rejection_reason": exact_refusal,
                "required_citations": not score["missing_evidence"] and not score["invalid_citations"]}
    target_missing = [cell for cell, row in operands.items() if row is None]
    basis_missing = [cell for cell, row in operands.items()
                     if row is not None and not (row["reporting_basis"] or {}).get("status") == "verified"]
    unit_missing = [cell for cell, row in operands.items()
                    if row is not None and (row["monetary_unit"] or {}).get("currency_status") != "verified"]
    diagnostic = "passed"
    if not all(criteria.values()):
        if target_missing:
            diagnostic = "missing_graph_observation"
        elif spec["cohort"] == "comparable_explicit_currency" and basis_missing:
            diagnostic = "reporting_basis_binding_missing"
        elif spec["id"] == "trade_payables_currency_unverified" and unit_missing:
            diagnostic = "source_currency_unknown_unexplained"
        elif answer and not criteria["reference_answer_or_abstention"] and trace["workflow_route"] == "definition_react":
            diagnostic = "text_span_mismatch"
        elif not exact_refusal:
            diagnostic = "rejection_reason_mismatch"
        elif not criteria["required_citations"]:
            diagnostic = "missing_or_invalid_citations"
        else:
            diagnostic = "answer_or_currency_mismatch"
    execution = trace["execution"] or {}
    return {
        "id": spec["id"], "cohort": spec["cohort"], "question": trace["question"],
        "question_origin": "TAT-QA" if "order" in spec else "source_reviewed_diagnostic",
        "context_id": trace["context_id"], "route": trace["workflow_route"],
        "source_assessment": spec["source_assessment"],
        "source_evidence": {k: locations[k]["text"] for k in dict.fromkeys(
            [*unit_positions, *basis_positions, *spec["evidence"]])},
        "graph_operands": operands, "missing_observations": target_missing,
        "missing_verified_basis": basis_missing, "missing_verified_currency": unit_missing,
        "tool_actions": actions, "execution_steps": execution.get("steps", []),
        "answer": score["answer"], "reference": score["reference"], "expected_rejection": spec.get("expected_reason"),
        "rejection": failure.get("cause"), "failure": failure or None,
        "valid_evidence": sorted(cited), "missing_evidence": score["missing_evidence"],
        "criteria": criteria, "passed": all(criteria.values()), "diagnostic": diagnostic,
    }


def run(config_path, output):
    require(not output.exists() or not any(output.iterdir()), "Choose an empty evaluation output")
    config = read(config_path)
    release = ROOT / config["release"]
    specs = config["inference"]
    paths, data = load_datasets(specs)
    questions = {q["id"]: q for case in specs for q in case["questions"]}
    require(len(questions) == sum(len(case["questions"]) for case in specs), "Duplicate evaluation ID")
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"config_sha256": sha(config_path), "release_sha256": sha(release),
                "dataset_sha256": {split: sha(path) for split, path in paths.items()},
                "number_of_contexts": len(specs), "number_of_questions": len(questions),
                "original_questions": sum("order" in q for q in questions.values())}
    save(output / "manifest.json", manifest)
    print("Run the pinned release on raw TAT-QA sources", flush=True)
    inference = output / "frozen"
    report = infer(release, specs, data, inference, dotenv_values(ENV))
    sources = {x["context_id"]: x for x in read_lines(inference / "sources.jsonl")}
    traces = {x["id"]: x["trace"] for x in read_lines(inference / "traces.jsonl")}
    graphs = read(inference / "graphs.json")
    rows = []
    for result in report["cases"]:
        trace = traces[result["id"]]
        cid = trace["context_id"]
        rows.append(summarize_case(questions[result["id"]], result, trace, graphs[cid], sources[cid]))
    require(len(rows) == len(questions), "Incomplete staged report")
    counts = Counter(r["cohort"] for r in rows)
    summary = {"cases": rows, "passed": sum(r["passed"] for r in rows), "total": len(rows),
               "cohorts": {k: {"passed": sum(r["passed"] for r in rows if r["cohort"] == k), "total": n}
                           for k, n in counts.items()},
               "diagnostics": dict(Counter(r["diagnostic"] for r in rows)),
               "manifest_sha256": sha(output / "manifest.json")}
    require(sha(release) == manifest["release_sha256"], "Release changed during evaluation")
    save(output / "report.json", summary)
    print(summary["cohorts"], summary["diagnostics"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/monetary_real_evaluation.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.config.resolve(), args.output.resolve())

