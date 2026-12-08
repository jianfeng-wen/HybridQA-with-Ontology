"""Run audited PPE graph repairs, counterfactual execution and unchanged-list controls."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import write_jsonl
from evaluate_list_repair import same_list
from evaluate_planner import jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.judge import judge, observation_selector
from fibo_hybridqa.list_retrieval import enumerate_candidates, listing_graph
from fibo_hybridqa.ppe_repair import apply_review
from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.query_planner import answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.table_interpretation import build_record

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT/"outputs/list_repair"
OUT = ROOT/"outputs/ppe_repair"


def answer_matches(answer, expected):
    if isinstance(expected,list):
        return same_list(answer,expected)
    return bool(answer and answer["kind"]=="numeric" and Decimal(answer["value"]) == Decimal(expected))


def main():
    schema = read(ROOT/"outputs/schema_hybrid_pilot/schema.json")
    profile = read(ROOT/"configs/ppe_repair.json")
    old_cases = {r["case_id"]:r for r in jsonl(OLD/"traces.jsonl") if r["arm"]=="combined"}
    repaired, reports = {}, []
    for mode, review in profile.items():
        path = OLD/"fresh/interpretation"/review["folder"]/"interpretation.json"
        original = read(path)
        record, changes = apply_review(original,review,mode)
        rows, issues, rdf = build_record(record,schema,retain_reported_amounts=mode=="reported_only")
        graph = {"context_id":record["context_id"],"observations":rows,
                 "dimensions":record["interpretation"]["dimensions"]+issues["inferred_units"]+issues["text_metrics"],
                 "decompositions":issues["decompositions"],"partitions":issues["partitions"]}
        folder = OUT/mode
        folder.mkdir(parents=True,exist_ok=True)
        save(folder/"interpretation.json",record)
        save(folder/"observations.json",graph)
        save(folder/"issues.json",issues)
        rdf.serialize(folder/"graph.ttl",format="turtle")
        before = read(OLD/"fresh/graphs"/review["folder"]/"observations.json")
        reports.append({"mode":mode,"context_id":record["context_id"],"source_sha256":review["source_sha256"],
                        "before_count":len(before["observations"]),"after_count":len(rows),
                        "reported_only_count":sum(r.get("normalization_status")=="reported_only" for r in rows),
                        "changes":changes})
        repaired[mode] = graph
    save(OUT/"construction_review.json",{"items":reports})

    replays = []
    for mode, case_id in (("gross_category","ppe_components"),("reported_only","ppe_other_layout")):
        old = old_cases[case_id]
        g = repaired[mode]
        cells = old["reference_cells"]
        by_cell = {r["cell_id"]:r for r in g["observations"]}
        dims = {d["id"]:d["label"] for d in g["dimensions"]}
        selectors = [observation_selector(by_cell[key],dims) for key in cells]
        query = {"operation":"list_observations","selectors":selectors}
        normalized = execute(g,query)
        reported = execute(g,{**query,"value_mode":"reported"})
        audit = {"case_id":case_id,"arm":"before_repair","reference_cells":cells,
                 "reference_answer":old["reference_answer"],"reference_kind":"list","candidates":old["candidates"],
                 "answer_match":old["answer_match"],"selected_cells":old["selected_cells"],"failure":old["failure"]}
        before = read(OLD/"fresh/graphs"/profile[mode]["folder"]/"observations.json")
        replays.append({"case_id":case_id,"before_judge":judge(audit,before),
                        "after_judge":judge({**audit,"arm":"after_repair",
                             "candidates":[{"cell_id":r["cell_id"],"observation_id":r["id"]} for r in g["observations"]],
                             "selected_cells":[o["cell_id"] for o in normalized["operands"]],
                             "failure":normalized["failure"],
                             "answer_match":same_list(normalized["answer"],old["reference_answer"])},g),
                        "normalized":normalized,"reported":reported,
                        "normalized_sum":execute(g,{**query,"operation":"sum"})})
    assert answer_matches(replays[0]["normalized"]["answer"],old_cases["ppe_components"]["reference_answer"])
    unknown = replays[1]
    assert unknown["normalized"]["failure"]["code"] == "normalization_scale_unknown"
    assert unknown["normalized_sum"]["failure"]["code"] == "normalization_scale_unknown"
    assert same_list(unknown["reported"]["answer"],
                     [["Computer equipment and software","14689"],["Furniture and equipment","2766"]])
    save(OUT/"replays.json",{"items":replays})

    validation = read(ROOT/"outputs/fibo_qa_validation/graphs/summary.json")["results"]
    graphs = {r["context_id"]:read(ROOT/"outputs/fibo_qa_validation/graphs"/r["folder"]/"observations.json")
              for r in validation}
    geographic = read(OLD/"fresh/graphs/f66be38f1c91a3da/observations.json")
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)
    jobs = []
    for mode,key in (("gross_category","ppe_components"),("reported_only","ppe_other_layout")):
        old = old_cases[key]
        jobs.append((key,repaired[mode],old["question"],old["reference_answer"],
                     "normalization_scale_unknown" if mode=="reported_only" else None,None))
    jobs.append(("ppe_as_reported",repaired["reported_only"],
        "List the 2019 amounts for Computer equipment and software and Furniture and equipment as printed, without converting or scaling the reported figures.",
        [["Computer equipment and software","14689"],["Furniture and equipment","2766"]],None,None))
    for key in ("intangible_fair_values","geographic_sales","technology_value","segment_total"):
        old = old_cases[key]
        g = geographic if key=="geographic_sales" else graphs[old["context_id"]]
        jobs.append((key,g,old["question"],old["reference_answer"],None,(old["candidates"],old["listing"])))

    def run(job):
        key,g,question,expected,expected_failure,saved = job
        candidates, listing = saved or enumerate_candidates(g,question,None,4)
        result = answer_question(listing_graph(g,candidates,listing),question,client)
        execution = result["execution"] or {}
        answer = execution.get("answer")
        if expected_failure:
            passed = not answer and (result["failure"] or {}).get("code") == expected_failure
        else:
            passed = answer_matches(answer,expected)
        return {**result,"case_id":key,"candidates":candidates,"listing":listing,"reference_answer":expected,
                "expected_failure":expected_failure,"passed":passed}
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(run,jobs))
    finally:
        client.close()
    write_jsonl(OUT/"traces.jsonl",outcomes)
    result = {"model":env["OPENAI_MODEL"],"notes":"Known repair cases and fixed regression controls; no new held-out estimate.",
              "items":[{"case_id":r["case_id"],"passed":r["passed"],"failure":r["failure"],
                        "answer":(r["execution"] or {}).get("answer")} for r in outcomes]}
    save(OUT/"evaluation.json",result)
    print(json.dumps([(r["case_id"],r["passed"],r["failure"]) for r in outcomes],ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

