"""Compare model-planned execution with prior manual traces and fresh source references."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_qa_pilot import score
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.query_planner import PROMPT, answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest

ROOT = Path(__file__).resolve().parents[1]


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def numeric_reference(annotation):
    answer = annotation["answer"]
    if isinstance(answer, list):
        answer, = answer
    scale = annotation["scale"]
    factor = {"": 1, "thousand": 1000, "million": 1000000, "billion": 1000000000,
              "percent": Decimal("0.01")}[scale]
    number = Decimal(str(answer).translate(str.maketrans("", "", "$€£, ")))
    return {"kind":"numeric","value":str(number * factor),
            "tolerance":"0.00005" if scale == "percent" else "0"}


def match_cells(predicted, expected, operation):
    if operation == "sum":
        return sorted(predicted) == sorted(expected)
    return predicted == expected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=["regression", "fresh"])
    args = parser.parse_args()
    output = ROOT / "outputs/planner"
    output.mkdir(parents=True, exist_ok=True)
    cases = []
    if args.group == "regression":
        for row in jsonl(ROOT / "outputs/qa_pilot/traces.jsonl"):
            cases.append({"id":row["case_id"],"question":row["question"],"graph":ROOT / row["graph"],
                          "operation":row["query"]["operation"],
                          "cells":[operand["cell_id"] for operand in row["operands"]],"expected":row["expected"],
                          "text_evidence":[item["evidence"] for step in row["steps"]
                                           for item in step.get("text_evidence", [])],
                          "control":row["group"] == "control"})
    else:
        index = {row["context_id"]:row for row in read(output / "graphs/summary.json")["results"]}
        questions = {row["id"]:row for row in jsonl(ROOT/"outputs/prepared/train/questions.jsonl")}
        for case in read(ROOT/"configs/planner_cases.json"):
            question = questions[case["question_id"]]
            graph = index[question["context_id"]]
            cases.append({**case,"id":case["question_id"],"question":question["question"],
                          "graph":output/"graphs"/graph["folder"]/"observations.json" if "folder" in graph else None,
                          "control":case["operation"] is None})
    graphs = {path:read(path) for path in {case["graph"] for case in cases if case["graph"]}}
    env = dotenv_values(ROOT / ".env")
    client = ModelClient(env)

    def run(case):
        graph = graphs.get(case["graph"])
        if graph is None:
            return {"plan":None,"execution":None,"failure":{"stage":"construction","code":"graph_unavailable"}}
        return answer_question(graph,case["question"],client)

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(run, cases))
    finally:
        client.close()

    gold = {}
    if args.group == "fresh":
        ids = {case["id"] for case in cases if not case["control"]}
        gold = {row["id"]:row["annotations"] for row in jsonl(ROOT/"outputs/prepared/train/supervision.jsonl")
                if row["id"] in ids}
    traces = []
    for case, result in zip(cases, results, strict=True):
        execution = result["execution"]
        plan = result["plan"]
        selected = [operand["cell_id"] for operand in (execution or {}).get("operands", [])]
        actual_text = [item["evidence"] for step in (execution or {}).get("steps", [])
                       for item in step.get("text_evidence", [])]
        expected = numeric_reference(gold[case["id"]]) if case["id"] in gold else case.get("expected")
        graph = graphs.get(case["graph"])
        available = {row["cell_id"] for row in (graph or {}).get("observations", [])}
        missing = sorted(set(case["cells"]) - available)
        operation_match = bool(plan and plan["query"] and plan["query"]["operation"] == case["operation"])
        evidence_match = match_cells(selected, case["cells"], case["operation"])
        if case.get("text_evidence"):
            evidence_match &= actual_text == case["text_evidence"]
        if case["control"]:
            evidence_match = None
        accepted_failure = None
        if case["control"]:
            failure = result["failure"] or {}
            if expected is None:
                accepted_failure = failure.get("code") in case.get("expected_failure_codes", ["unsupported_operation"])
            else:
                alternatives = {
                    "ambiguous_observation":{"ambiguous"},
                    "no_matching_observation":{"insufficient_information"},
                    "sum_requires_explicit_detail_categories":{"unsupported_operation"},
                }
                code = expected["failure_code"]
                accepted_failure = failure.get("code") in ({code} | alternatives.get(code, set()))
        valid_query = bool(execution and (execution["failure"] or {}).get("stage") != "query")
        traces.append({**result,"case_id":case["id"],"question":case["question"],"control":case["control"],
                       "reference_operation":case["operation"],"reference_cells":case["cells"],
                       "reference_text_evidence":case.get("text_evidence", []),
                       "missing_reference_cells":missing,"expected":expected,"valid_query":valid_query,
                       "operation_match":operation_match,"evidence_match":evidence_match,
                       "answer_match":score(execution or {},expected) if expected and execution and not case["control"] else
                                      False if not case["control"] else None,
                       "control_passed":accepted_failure})
    with (output / f"{args.group}_traces.jsonl").open("w",encoding="utf-8") as stream:
        for row in traces:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    scored = [row for row in traces if not row["control"]]
    summary = {"group":args.group,"prompt_sha256":digest(PROMPT),"model":env.get("OPENAI_MODEL"),
               "cases":len(traces),"scored":len(scored),"controls":len(traces)-len(scored),
               "control_passed":sum(bool(row["control_passed"]) for row in traces),
               "valid_query":sum(row["valid_query"] for row in scored),
               "answered":sum(bool((row["execution"] or {}).get("answer")) for row in scored),
               "operation_match":sum(row["operation_match"] for row in scored),
               "evidence_match":sum(bool(row["evidence_match"]) for row in scored),
               "answer_match":sum(bool(row["answer_match"]) for row in scored),
               "missing_graph_coverage":sum(bool(row["missing_reference_cells"]) for row in scored),
               "failure_codes":dict(Counter(row["failure"]["code"] for row in traces if row["failure"]))}
    save(output / f"{args.group}_evaluation.json",summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

