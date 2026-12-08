"""Diagnose the frozen test arithmetic traces and validate isolated candidate changes."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_construction_judge import selectors
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.arithmetic import execute_annual_revenue, with_revenue_partitions
from fibo_hybridqa.frozen_runtime import ROUTING_GUIDANCE, Runtime
from fibo_hybridqa.function_library import run_function
from fibo_hybridqa.qa_operators import Query
from fibo_hybridqa.query_planner import PROMPT, answer_question
from fibo_hybridqa.text_evidence import select_span
from prepare_arithmetic_revision import OUT
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, paths, read, save, sha, write_jsonl
from run_formal_evaluation import read_lines
from score_formal_evaluation import gold_by_id, inputs, match

GUIDANCE = """
An explicit request to sum the same revenue row across separately identified fiscal years can use sum,
with one selector per requested year, even if the row is named total revenue. This is a separate case
from summing different categories in one year. Leave year-end balances to the ordinary execution checks.
"""


def artifacts(directory):
    source = {s["context_id"]: s for s in read_lines(directory / "sources.jsonl")}
    graph = {r["context_id"]: read(directory / "graphs" / r["folder"] / "observations.json")
             for r in read(directory / "graphs/summary.json")["results"] if r["status"] == "success"}
    issues = {r["context_id"]: read(directory / "graphs" / r["folder"] / "issues.json")["issues"]
              for r in read(directory / "graphs/summary.json")["results"] if r["status"] == "success"}
    return graph, source, issues


def execute_candidate(runtime, graph, source, question, query, client=None):
    if query.operation == "share" and any(p["kind"] == "source_reconciled_revenue" for p in graph["partitions"]):
        members = [s.model_dump(exclude_none=True) for s in query.selectors]
        if len(members) >= 2 and query.presentation == "signed" and query.value_mode == "normalized":
            return {"route": "registered_function", **run_function(graph, runtime.definition,
                                                                  {"members": members[:-1], "whole": members[-1]})}
    resolver = (lambda row: select_span(question, row, client)) if client else None
    return {"route": "native_operator", **execute_annual_revenue(graph, source, question, query, text_resolver=resolver)}


def diagnose(runtime):
    graph, source, issues = artifacts(FORMAL)
    _, loc, questions = inputs()
    gold = gold_by_id()
    predictions = {r["question_id"]: r for r in read_lines(FORMAL / "scored_predictions.jsonl") if r["arm"] == "direct"}
    cases = []
    for item in read_lines(FORMAL / "scored_predictions.jsonl"):
        if item["arm"] != "frozen_auto" or item["stratum"] != "table_arithmetic":
            continue
        cid, key = item["context_id"], item["question_id"]
        q = questions[key]
        available = {o["cell_id"] for o in graph[cid]["observations"]}
        missing = set(item["gold_table"]) - available
        failure = (item["failure"] or {}).get("code")
        case_type = ("correct" if item["correct"] else "missing_observation" if missing else
                     "time_aggregation_blocked" if failure == "incompatible_period" else
                     "missing_partition" if failure == "unverified_membership" else "annotation_direction_difference")
        actual = item["answer"]
        effective_order = []
        if item.get("trace", {}).get("execution"):
            effective_order = [o["cell_id"] for o in item["trace"]["execution"].get("operands", [])]
        replay = None
        if case_type in {"time_aggregation_blocked", "missing_partition"}:
            query = Query.model_validate(item["trace"]["plan"]["query"])
            g = with_revenue_partitions(graph[cid], source[cid])
            execution = execute_candidate(runtime, g, source[cid], q, query)
            replay = {"execution": execution, "matched": match(execution["answer"], gold[key][0]),
                      "plan_origin": "frozen_trace", "retrospective": True}
        cases.append({"question_id": key, "context_id": cid, "question": q, "classification": case_type,
                      "frozen_correct": item["correct"], "frozen_answer": actual, "failure": item["failure"],
                      "baseline_answer": predictions[key]["answer"], "baseline_correct": predictions[key]["correct"],
                      "plan": item["trace"].get("plan"), "operand_order": effective_order,
                      "reference": item["reference"], "derivation": gold[key][0]["derivation"],
                      "gold_cells": {k: loc[cid][k]["text"] for k in item["gold_table"]},
                      "missing_cells": sorted(missing), "construction_issues": [x for x in issues[cid] if x["cell_id"] in missing],
                      "candidate_replay": replay})
    write_jsonl(OUT / "test_arithmetic_diagnosis.jsonl", cases)
    return cases


def development(runtime, env):
    graphs, sources, _ = artifacts(OUT)
    sample = read(OUT / "dev_sample.json")
    dev = paths()[0]
    if sha(dev) != sample["dataset_sha256"]:
        raise ValueError("Development input changed")
    refs = {f"dev:{q['uid']}": q for r in read(dev) for q in r["questions"]}
    client = ModelClient(env)

    def solve(case):
        cid, q = case["context_id"], case["question"]
        g = graphs[cid]
        revised = with_revenue_partitions(g, sources[cid])
        old = runtime.answer(g, q, client)
        if revised["observations"]:
            new = answer_question(revised, q, client, planner_prompt=PROMPT + ROUTING_GUIDANCE + GUIDANCE,
                                  query_executor=lambda graph, query: execute_candidate(
                                      runtime, graph, sources[cid], q, query, client))
        else:
            new = old
        outcome = {"reference": {k: refs[case["id"]][k] for k in ("answer", "scale", "derivation")}}
        for arm, reply in (("frozen", old), ("candidate", new)):
            outcome[arm] = {"trace": reply, "matched": match((reply["execution"] or {}).get("answer"), refs[case["id"]])}
        return {**case, **outcome, "added_partitions": len(revised["partitions"]) - len(g["partitions"])}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(solve, sample["questions"]))
        # A source-derived share in the same development data independently checks the arithmetic.
        cid = next(x for x in graphs if x.endswith("6aa15859-a841-47eb-ad04-a441599cf05c"))
        g = graphs[cid]
        q = "What percentage of the total revenue in 2018 came from client services?"
        revised = with_revenue_partitions(g, sources[cid])
        query = Query(operation="share", selectors=selectors(g, ["r4c1", "r5c1"]))
        args = [s.model_dump(exclude_none=True) for s in query.selectors]
        before = run_function(g, runtime.definition, {"members": args[:-1], "whole": args[-1]})
        after = execute_candidate(runtime, revised, sources[cid], q, query)
        direct_plan = answer_question(revised, q, client, planner_prompt=PROMPT + ROUTING_GUIDANCE + GUIDANCE,
                                      query_executor=lambda graph, query: execute_candidate(
                                          runtime, graph, sources[cid], q, query, client))
        manual = {"question": q, "context_id": cid, "reference_cells": ["r4c1", "r5c1"],
                  "before": before, "after": after, "live_candidate": direct_plan}
    finally:
        client.close()
    write_jsonl(OUT / "dev_replay.jsonl", rows)
    save(OUT / "dev_share_probe.json", manual)
    return rows, manual


def main():
    env = dotenv_values(ENV)
    runtime = Runtime(RELEASE, env)
    diagnoses = diagnose(runtime)
    dev, share = development(runtime, env)
    result = {"release_id": runtime.release_id, "orig_test_report_sha256": sha(FORMAL / "report.json"),
              "arithmetic_cases": len(diagnoses), "root_causes": dict(Counter(c["classification"] for c in diagnoses)),
              "retrospective_replays": {"cases": sum(c["candidate_replay"] is not None for c in diagnoses),
                                        "matched": sum(c["candidate_replay"]["matched"]
                                                       for c in diagnoses if c["candidate_replay"])},
              "dev_original": {"questions": len(dev), **{arm: sum(c[arm]["matched"] for c in dev)
                                                         for arm in ("frozen", "candidate")}},
              "dev_source_derived_share": {"before": share["before"]["failure"],
                                           "after": share["after"]["answer"],
                                           "live_candidate_answer": (share["live_candidate"]["execution"] or {}).get("answer")}}
    save(OUT / "report.json", result)
    print(result)


if __name__ == "__main__":
    main()

