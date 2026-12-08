"""Run threshold and recovery acceptance cases on fixed report graphs."""
from concurrent.futures import ThreadPoolExecutor
import sys

from dotenv import dotenv_values

from evaluate_fibo_holdout import CONSTRUCTION, freeze
from evaluate_graph_react import OUT as PRIOR
from evaluate_period_bindings import OUT as PERIOD_BINDING
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.react_agent import PROMPT, RECOVERY_PROMPT, run_react
from fibo_hybridqa.candidate.threshold_count import ThresholdCount, execute_threshold_count
from prepare_formal_evaluation import ENV, ROOT, digest, read, save, sha, write_jsonl
from prepare_period_reasoning import OUT as PERIOD, prepare
from run_formal_evaluation import read_lines
from score_formal_evaluation import match

OUT = ROOT / "outputs/react_threshold"
CONFIG = ROOT / "configs/threshold_count_validation.json"


def evaluate():
    manifest = read(OUT / "manifest.json")
    fresh_sources = read_lines(OUT / "sources.jsonl")
    if sha(CONFIG) != manifest["config_sha256"] or digest(fresh_sources) != manifest["sources_digest"]:
        raise ValueError("New-table sample changed")
    snapshots = {tag: read(CONSTRUCTION / "graphs" / f"{tag}.json")["candidate"]
                 for tag in ("cubic", "gaslog", "support")}
    snapshots["financial_summary"] = read(PERIOD_BINDING / "comparison_graphs.json")["financial_summary"]["candidate"]
    table, = read(CONFIG)["tables"]
    snapshots["bell_wireless"] = read(OUT / "graphs.json")["test_gold:" + table["uid"]]
    sources = {row["context_id"]: row for row in [
        *read_lines(CONSTRUCTION / "sources.jsonl"), *read_lines(PERIOD / "sources.jsonl"), *fresh_sources,
    ]}
    old = {row["id"]: row for row in read_lines(PRIOR / "traces.jsonl")}
    jobs = []
    for key in ("net_income_retrieval_stress", "operating_income_retrieval_stress", "fiscal_year_end", "loss_lookup"):
        row = old[key]
        jobs.append({k: row[k] for k in ("id", "table", "question", "reference", "expected_cells", "initial_limit")})
    cubic = old["unsupported_threshold"]
    base = {"table": "cubic", "question": cubic["question"], "reference": {"answer": 2, "scale": ""},
            "expected_cells": ["r2c0", "r3c0", "r2c3", "r3c3", "r4c3"]}
    jobs.extend({"id": key, "initial_limit": limit, **base}
                for key, limit in (("cubic_threshold", 8), ("cubic_threshold_stress", 1)))
    for case, answer, label_cells in zip(table["cases"], (3, 4), (["r1c0", "r2c0", "r4c0"], ["r1c0", "r2c0", "r4c0", "r5c0"]),
                                        strict=True):
        jobs.append({**case, "table": table["tag"], "reference": {"answer": answer, "scale": ""},
                     "initial_limit": 8, "expected_cells": label_cells + ["r1c4", "r2c4", "r4c4", "r5c4"]})
    freeze(OUT / "evaluation_manifest.json", {
        "jobs": jobs, "graphs_sha256": {tag: digest(graph) for tag, graph in snapshots.items()},
        "prior_traces_sha256": sha(PRIOR / "traces.jsonl"), "prompt_sha256": digest(PROMPT + RECOVERY_PROMPT),
        "max_tools": 4,
    })

    # Same Bell source, distinct failures when a candidate or a constructed observation is removed.
    bell = snapshots[table["tag"]]
    source = sources[bell["context_id"]]
    question = table["cases"][0]["question"]
    action = ThresholdCount(action="threshold_count", metric="% CHANGE", operator="lt", threshold_percent="50")
    incomplete = {**bell, "observations": [row for row in bell["observations"] if row["cell_id"] != "r5c4"]}
    missing_candidate = execute_threshold_count(incomplete, bell, source, question, action)
    missing_graph = execute_threshold_count(incomplete, incomplete, source, question, action)
    if (missing_candidate["failure"]["code"] != "incomplete_threshold_candidates"
            or missing_graph["failure"]["code"] != "incomplete_threshold_graph"
            or missing_candidate["failure"]["missing_cells"] != ["r5c4"]
            or missing_graph["failure"]["missing_cells"] != ["r5c4"]):
        raise ValueError("Missing candidate versus graph guard failed")

    client = ModelClient(dotenv_values(ENV))

    def solve(case):
        graph = snapshots[case["table"]]
        result = run_react(graph, sources[graph["context_id"]], case["question"], client,
                           initial_limit=case["initial_limit"], enable_threshold_recovery=True)
        execution = result["execution"] or {}
        answer = execution.get("answer")
        valid = {c["location"] for c in execution.get("citations", [])}
        failures = [event.get("observation", {}).get("failure") for event in result["events"]]
        recovery_steps = [event for event in result["events"] if event.get("observation", {}).get("added_cells")]
        historical_id = "unsupported_threshold" if case["id"].startswith("cubic_") else case["id"]
        prior = old.get(historical_id, {}).get("arms", {}).get("react")
        metrics = {"correct": match(answer, case["reference"]),
                   "all_expected_cited": set(case["expected_cells"]) <= valid,
                   "recovered_after_failure": bool(recovery_steps and any(
                     f and f.get("missing_cells") for f in failures) and answer),
                   "answer": answer, "tool_calls": result["tool_calls"], "failure": result["failure"],
                   "added_cells": sorted({cell for event in recovery_steps
                                           for cell in event["observation"]["added_cells"]})}
        print(case["id"], metrics, flush=True)
        previous = None if prior is None or case["id"] == "cubic_threshold_stress" else {
            key: prior[key] for key in ("correct", "all_expected_cited", "answer", "failure")}
        return {**case, "v11_archived": previous, "v12": metrics, "trajectory": result}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            cases = list(pool.map(solve, jobs))
    finally:
        client.close()
    write_jsonl(OUT / "traces.jsonl", cases)
    save(OUT / "report.json", {"trace_sha256": sha(OUT / "traces.jsonl"),
                              "correct_and_cited": sum(row["v12"]["correct"] and row["v12"]["all_expected_cited"]
                                                       for row in cases),
                              "cases": [{k: v for k, v in row.items() if k != "trajectory"} for row in cases],
                              "missing_controls": {"candidate": missing_candidate["failure"],
                                                   "graph": missing_graph["failure"]}})


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "prepare":
        prepare(OUT, CONFIG)
    elif command == "evaluate":
        evaluate()
    else:
        raise ValueError("Expected prepare or evaluate")
