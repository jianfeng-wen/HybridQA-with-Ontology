"""Replay the Judge target and compare list operator and category retrieval independently."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import sha, write_jsonl
from evaluate_planner import jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.judge import observation_selector
from fibo_hybridqa.list_retrieval import enumerate_candidates, listing_graph
from fibo_hybridqa.observation_retrieval import rank
from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.query_planner import LIST_GUIDANCE, PROMPT, answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest

ROOT = Path(__file__).resolve().parents[1]
PRIOR = ROOT/"outputs/fibo_qa_validation"
OUT = ROOT/"outputs/list_repair"
LIMIT = 4
ARMS = {"baseline":(False,False),"operator_only":(True,False),
        "retrieval_only":(False,True),"combined":(True,True)}


def load_graphs(folder):
    return {r["context_id"]:read(folder/r["folder"]/"observations.json")
            for r in read(folder/"summary.json")["results"] if r["status"] == "success"}


def same_list(answer, expected):
    if not answer or answer["kind"] != "list" or expected is None:
        return False
    return sorted((r["category"].casefold(),Decimal(r["value"])) for r in answer["value"]) == sorted(
        (label.casefold(),Decimal(value)) for label,value in expected
    )


def main():
    traces = [t for t in jsonl(PRIOR/"traces.jsonl") if t["arm"]=="labels_text_fibo"]
    old = {t["case_id"]:t for t in traces}
    target = old["intangible_fair_values"]
    reference = target["reference_cells"]
    graphs = load_graphs(PRIOR/"graphs")
    graph = graphs[target["context_id"]]
    fresh_graphs = load_graphs(OUT/"fresh/graphs")
    case_path = ROOT/"configs/list_repair_cases.json"
    fresh = read(case_path)
    mappings = {}
    for record in read(PRIOR/"mapping_review.json")["items"]:
        if record["status"] == "reference" and record["context_id"] == target["context_id"]:
            mappings.setdefault(record["dimension_id"],[]).append(record)
    rows = {r["cell_id"]:r for r in graph["observations"]}
    names = {r["id"]:r["label"] for r in graph["dimensions"]}
    manual = execute(graph,{"operation":"list_observations","selectors":[
        observation_selector(rows[cell],names) for cell in reference
    ]})
    assert same_list(manual["answer"],target["reference_answer"])
    save(OUT/"manual_replay.json",{"case_id":target["case_id"],"reference_cells":reference,
         "reference_answer":target["reference_answer"],"verified":True,"execution":manual})
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)

    def solve(job):
        group, case, arm = job
        operator, retrieval = ARMS[arm]
        if group == "fresh":
            g = fresh_graphs[case["context"]]
            refs = None
            expected = case["cells"]
            expected_value = case["expected"]
        else:
            g = graphs[case["context_id"]]
            refs = mappings if group=="target" else None
            expected = case["reference_cells"]
            expected_value = case["reference_answer"]
        if group == "control":
            candidates, listing = case["candidates"], None
        elif retrieval:
            candidates, listing = enumerate_candidates(g,case["question"],refs,LIMIT)
        elif group != "fresh":
            candidates, listing = case["candidates"], None
        else:
            candidates, listing = rank(g,case["question"],refs,LIMIT,include_evidence=True),None
        view = listing_graph(g,candidates,listing)
        if not view["observations"]:
            result = {"question":case["question"],"plan":None,"execution":None,
                      "failure":{"stage":"construction","code":"empty_candidate_graph"}}
        else:
            result = answer_question(view,case["question"],client,enable_listing=operator)
        execution = result["execution"] or {}
        answer = execution.get("answer")
        selected = [it["cell_id"] for it in execution.get("operands",[])]
        recall = set(expected) <= {c["cell_id"] for c in candidates}
        full = set(expected) <= {o["cell_id"] for o in g["observations"]}
        match = (bool(answer and answer["kind"]=="numeric" and Decimal(answer["value"])==Decimal(expected_value))
                 if group=="control" else same_list(answer,expected_value))
        code = None
        if not full:
            code = "reference_not_constructed"
        elif not recall:
            code = "reference_outside_candidates"
        elif group!="control" and not operator:
            code = "list_operator_disabled"
        elif not match:
            has_category = all(any(row["cell_id"] == cell and row["bindings"].get("category")
                                   for row in g["observations"]) for cell in expected)
            code = "missing_category_binding" if group != "control" and not has_category else (
                (result["failure"] or {}).get("code","answer_or_plan_mismatch"))
        return {**result,"group":group,"case_id":case["case_id"] if group!="fresh" else case["id"],
                "arm":arm,"list_operator_enabled":operator,"category_retrieval_enabled":retrieval,
                "reference_cells":expected,"reference_answer":expected_value,"candidates":candidates,
                "listing":listing,"selected_cells":selected,"full_graph_coverage":full,
                "all_reference_recalled":recall,"evidence_match":set(selected)==set(expected),
                "answer_match":match,"diagnosis":code}

    jobs = [("target",target,arm) for arm in ARMS]
    jobs += [("control",old[key],arm) for key in ("technology_value","segment_total") for arm in ("baseline","combined")]
    jobs += [("fresh",case,"combined") for case in fresh]
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(solve,jobs))
    finally:
        client.close()
    write_jsonl(OUT/"traces.jsonl",outcomes)
    fields = ("group","case_id","arm","all_reference_recalled","evidence_match","answer_match","diagnosis")
    report = {"model":env["OPENAI_MODEL"],"top_k":LIMIT,"fresh_cases_sha256":sha(case_path),
              "planner_prompt_sha256":digest(PROMPT),"list_guidance_sha256":digest(LIST_GUIDANCE),
              "judge_input_sha256":sha(ROOT/"outputs/judge_pilot/diagnoses.json"),
              "items":[{k:r[k] for k in fields} for r in outcomes]}
    save(OUT/"evaluation.json",report)
    print(json.dumps(report["items"],ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

