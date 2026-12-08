"""Replay the known KPI failure and exercise the candidate on controlled, source-backed cases."""
from decimal import Decimal

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.kpi_comparison import GUIDANCE, execute_kpi_difference
from fibo_hybridqa.candidate.monetary_units import observation_views
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.frozen_runtime import ROUTING_GUIDANCE, Runtime
from fibo_hybridqa.query_planner import PROMPT, answer_question
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.semantic_linking import payload
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, read, save, sha, write_jsonl
from prepare_unit_revision import OUT as UNITS
from run_formal_evaluation import read_lines
from score_formal_evaluation import match

OUT = ROOT / "outputs/kpi_revision"
CASH_ID = "test_gold:d82ccbf862bbea0c2a60bf0f08df9c5d"
RATIO_ID = "test_gold:3bff27eb2944cb199f863d6eb50bb06d"
CASES = [
    ("signed_shortfall", "In 2022, what was actual minus target for reported cash receipts?", ["actual", "target"], "-15000"),
    ("reverse_order", "In 2022, what was target minus actual for reported cash receipts?", ["target", "actual"], "15000"),
    ("zero_difference", "In 2022, what was the difference between actual and target operating cash flow?",
     ["actual", "target"], "0"),
]


def fixture(schema):
    source, _, _ = adapt_context({"table": {"uid": "kpi-controlled", "table": [
        ["USD in thousands", "2022 actual", "2022 target", "2022 threshold"],
        ["Reported cash receipts", "80", "95", "75"],
        ["Operating cash flow", "50", "50", "40"],
    ]}, "paragraphs": [], "questions": []}, "controlled")
    source = payload(source)

    def dimension(id_, kind, label, loc, quote, unit_kind=None, scale=None):
        return {"id": id_, "kind": kind, "label": label, "unit_kind": unit_kind, "scale": scale,
                "evidence": [{"source": loc, "quote": quote}]}

    dims = [dimension("year", "period", "2022", "r0c1", "2022"),
            dimension("usd", "unit", "USD in thousands", "r0c0", "USD in thousands", "money", 1000)]
    roles = ["actual", "target", "threshold"]
    metrics = ["Reported cash receipts", "Operating cash flow"]
    dims.extend(dimension(role, "category", role, f"r0c{column}", role) for column, role in enumerate(roles, 1))
    dims.extend(dimension(f"metric{row}", "metric", metric, f"r{row}c0", metric)
                for row, metric in enumerate(metrics, 1))
    cells = [{"cell_id": f"r{row}c{col}", "classification": "observation",
              "dimension_ids": [f"metric{row}", "year", "usd", role], "reason": "explicit KPI amount"}
             for row in (1, 2) for col, role in enumerate(roles, 1)]
    record = {"context_id": source["context_id"], "source": source, "source_sha256": digest(source),
              "interpretation": {"dimensions": dims, "cells": cells, "text_links": []}}
    _, graph, _ = observation_views(record, schema)
    return source, graph


def candidate(graph, source, question, client):
    return answer_question(graph, question, client, planner_prompt=PROMPT + ROUTING_GUIDANCE + GUIDANCE,
                           query_executor=lambda g, q: execute_kpi_difference(g, source, question, q))


def amount(trace):
    return (trace.get("execution") or {}).get("answer")


def main():
    env = dotenv_values(ENV)
    runtime = Runtime(RELEASE, env)
    OUT.mkdir(parents=True, exist_ok=True)
    source, graph = fixture(runtime.schema)
    save(OUT / "controlled_source.json", source)
    save(OUT / "controlled_observations.json", graph)
    prior = {r["question_id"]: r for r in read_lines(UNITS / "test_diagnostic.jsonl")}
    cash, ratio = prior[CASH_ID], prior[RATIO_ID]
    cid = cash["context_id"]
    test_source = read(FORMAL / "interpretation" / digest(cid)[:16] / "interpretation.json")["source"]
    test_graph = read(UNITS / "candidate_graphs" / "test_diagnostic" / digest(cid)[:16] / "observations.json")
    client = ModelClient(env)
    try:
        controlled = []
        for cid, question, roles, expected in CASES:
            before = runtime.answer(graph, question, client)
            after = candidate(graph, source, question, client)
            execution = after.get("execution") or {}
            step = next((s for s in execution.get("steps", []) if s.get("operation") == "same_period_actual_target_difference"), {})
            correct = bool(amount(after) and Decimal(amount(after)["value"]) == Decimal(expected)
                           and (step.get("roles") == roles or (expected == "0" and set(step.get("roles", [])) == set(roles))))
            controlled.append({"case_id": cid, "question": question, "expected_roles": roles, "expected_value": expected,
                               "before": before, "after": after, "passed": correct})
        replay = execute_kpi_difference(test_graph, test_source, cash["question"], cash["candidate_trace"]["plan"]["query"])
        cash_live = candidate(test_graph, test_source, cash["question"], client)
        ratio_trace = ratio["candidate_trace"]
        ratio_replay = execute_kpi_difference(test_graph, test_source, ratio["question"], ratio_trace["plan"]["query"])
    finally:
        client.close()
    save(OUT / "test_replay.json", {"case_id": CASH_ID, "question": cash["question"],
                                  "reference": cash["reference"], "before": cash["candidate_trace"],
                                  "same_plan_execution": replay, "new_plan_trace": cash_live,
                                  "same_plan_match": match(replay["answer"], cash["reference"]),
                                  "new_plan_match": match(amount(cash_live), cash["reference"]),
                                  "ratio_control": {"case_id": RATIO_ID, "answer": ratio_replay["answer"],
                                                    "same_execution": ratio_replay == {
                                                        k: v for k, v in ratio_trace["execution"].items() if k != "route"},
                                                    "strict_match": match(ratio_replay["answer"], ratio["reference"])}})
    write_jsonl(OUT / "controlled_replay.jsonl", controlled)
    result = {"release_id": runtime.release_id, "formal_report_sha256": sha(FORMAL / "report.json"),
              "candidate_rule_sha256": sha(ROOT / "src/fibo_hybridqa/candidate/kpi_comparison.py"),
              "test_replay": {k: v for k, v in read(OUT / "test_replay.json").items()
                              if k in {"case_id", "same_plan_match", "new_plan_match", "ratio_control"}},
              "controlled_cases": {"count": len(controlled), "passed": sum(r["passed"] for r in controlled),
                                   "baseline_answers": sum(amount(r["before"]) is not None for r in controlled)}}
    save(OUT / "report.json", result)
    print(result)


if __name__ == "__main__":
    main()

