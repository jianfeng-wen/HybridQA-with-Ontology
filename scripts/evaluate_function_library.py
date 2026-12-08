"""Synthesize a typed function, validate it and replay one controlled repair."""
from copy import deepcopy
from decimal import Decimal, localcontext
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import write_jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.function_library import answer_with_function, propose_function_repair, run_function, synthesize
from fibo_hybridqa.judge import observation_selector
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import compact, number

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/"outputs/function_share_pilot"

POSITIVE = [
    ("sales",["r3c1","r4c1"],"r8c1","15687000","93662000"),
    ("sales",["r3c3"],"r8c3","11486000","103350000"),
    ("stock",["r5c1","r6c1"],"r8c1","55153000","289928000"),
    ("stock",["r6c2"],"r8c2","13591000","240056000")
]


def graph_with_reviewed_partitions(profile):
    graph = read(ROOT/profile["graph"])
    source = read(ROOT/profile["interpretation"])["source"]
    if digest(graph)!=profile["graph_sha256"] or digest(source)!=profile["source_sha256"]:
        raise ValueError("Reviewed partition source changed")
    locations, _ = compact(source)
    observations = {o["cell_id"]:o for o in graph["observations"]}
    totals, rows = profile["whole_row"], profile["detail_rows"]
    if rows != list(range(rows[0],totals)):
        raise ValueError("Review must cover every contiguous detail row")
    partitions = []
    for col in profile["columns"]:
        member_keys = [f"r{r}c{col}" for r in rows]
        total_key = f"r{totals}c{col}"
        members = [observations[k] for k in member_keys]
        whole = observations[total_key]
        all_rows = members+[whole]
        axes = ("metric","period","unit","subject")
        if any(any(row["bindings"][axis]!=whole["bindings"][axis] for axis in axes)
               or row.get("currency")!=whole.get("currency") for row in members):
            raise ValueError("Period/unit/subject mismatch in reviewed components")
        categories = [tuple(row["bindings"]["category"]) for row in all_rows]
        if any(len(ids)!=1 for ids in categories) or len(set(categories)) != len(all_rows):
            raise ValueError("Detail and total categories must be separate")
        for key,row in zip(member_keys+[total_key],all_rows,strict=True):
            if (row["source_id"]!=locations[key]["source_id"] or
                number(locations[key]["text"])*Decimal(row["normalization_factor"])!=Decimal(row["normalized_value"])):
                raise ValueError("Normalized numbers must reconcile with source cells")
        if sum(Decimal(r["normalized_value"]) for r in members)!=Decimal(whole["normalized_value"]):
            raise ValueError("Source details do not reconcile to their total")
        evidence_keys = [*[f"r{r}c0" for r in rows],f"r{totals}c0",*member_keys,total_key]
        partitions.append({"id":"partition:"+digest([whole["id"],member_keys])[:20],
                           "kind":"reviewed_category_total","whole":whole["id"],"members":[r["id"] for r in members],
                           "evidence":[{"source_id":locations[k]["source_id"],"quote":locations[k]["text"]}
                                       for k in evidence_keys]})
    return {**graph,"partitions":[*graph.get("partitions",[]),*partitions]}


def arguments(graph,members,whole):
    rows = {r["cell_id"]:r for r in graph["observations"]}
    dimensions = {d["id"]:d["label"] for d in graph["dimensions"]}
    return {"members":[observation_selector(rows[key],dimensions) for key in members],
            "whole":observation_selector(rows[whole],dimensions)}


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    profile = read(ROOT/"configs/function_share_pilot.json")
    graphs = {name:graph_with_reviewed_partitions(review) for name,review in profile.items()}
    for name, graph in graphs.items():
        save(OUT/f"{name}_graph.json",graph)
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)
    try:
        definition, usage = synthesize(client)
    finally:
        client.close()
    save(OUT/"synthesized_definition.json",{"model":env["OPENAI_MODEL"],"definition":definition,**usage})
    cases = []
    def run_case(case,graph,args,*,expected_code=None,expected_answer=None):
        result = run_function(graph,definition,args)
        actual = (result["failure"] or {}).get("code")
        passed = actual==expected_code if expected_code else (
            result["answer"] is not None and Decimal(result["answer"]["value"])==expected_answer)
        cases.append({"case_id":case,"expected_code":expected_code,
                      "expected_answer":str(expected_answer) if expected_answer is not None else None,
                      "passed":passed,**result})
    for i,(name,members,whole,numerator,denominator) in enumerate(POSITIVE,1):
        with localcontext() as ctx:
            ctx.prec = 40
            expected = Decimal(numerator)/Decimal(denominator)
        run_case(f"positive_{name}_{i}",graphs[name],arguments(graphs[name],members,whole),expected_answer=expected)
    sales = graphs["sales"]
    base = arguments(sales,["r3c1"],"r8c1")
    run_case("duplicate_member",sales,{**base,"members":base["members"]*2},expected_code="duplicate_operands")
    run_case("total_used_as_member",sales,{**base,"members":[base["whole"]]},expected_code="duplicate_operands")
    run_case("mixed_year",sales,arguments(sales,["r3c3"],"r8c1"),expected_code="function_period_mismatch")
    run_case("missing_membership",{**sales,"partitions":[]},base,expected_code="unverified_membership")
    zero = deepcopy(sales)
    for row in zero["observations"]:
        if row["cell_id"] == "r8c1":
            row["normalized_value"] = "0"
    run_case("zero_denominator",zero,base,expected_code="zero_denominator")

    bad_definition = {**definition,"steps":[s for s in definition["steps"] if s!="check_same_period"]}
    maturity = read(ROOT/"outputs/frozen_dev_numeric_revision/graphs/76fc2844bb431cba/observations.json")
    mixed = arguments(maturity,["r2c3","r2c4"],"r2c1")
    before = run_function(maturity,bad_definition,mixed,pilot_allow_unguarded=True)
    suggestion = propose_function_repair(bad_definition,before)
    if suggestion["status"]!="proposed":
        raise ValueError("Mixed-period fixture did not reproduce missing guard")
    repaired = suggestion["definition"]
    after = run_function(maturity,repaired,mixed)
    replayed = []
    for name,members,whole,_,_ in POSITIVE:
        args = arguments(graphs[name],members,whole)
        old_positive = run_function(graphs[name],bad_definition,args,pilot_allow_unguarded=True)
        new_positive = run_function(graphs[name],repaired,args)
        replayed.append({"table":name,"whole":whole,"before":old_positive,"after":new_positive,
                         "same_answer":bool(old_positive["answer"] and old_positive["answer"]==new_positive["answer"])})
    accepted = (bool(before["answer"]) and (after["failure"] or {}).get("code")=="function_period_mismatch"
                and all(r["same_answer"] for r in replayed) and all(r["passed"] for r in cases))
    repair_report = {"controlled_fault":"removed check_same_period from generated function",
                                  "suggestion":suggestion,"before":before,"after":after,
                                  "positive_replays":replayed,"accepted":accepted}
    save(OUT/"repair_replay.json",repair_report)
    write_jsonl(OUT/"validation_traces.jsonl",cases)
    report = {"model":env["OPENAI_MODEL"],"tables":list(graphs),"positive_passed":sum(r["passed"] for r in cases[:4]),
              "positive_total":4,"negative_passed":sum(r["passed"] for r in cases[4:]),"negative_total":len(cases)-4,
              "repair_accepted":accepted}
    save(OUT/"evaluation.json",report)
    if not accepted:
        raise ValueError("Function not eligible for the trial registry")
    save(OUT/"registry.json",{"status":"validated_trial","functions":{
         repaired["name"]:{"definition":repaired,"definition_sha256":digest(repaired),
                           "validation_report":"evaluation.json","validation_report_sha256":digest(report),
                           "repair_report":"repair_replay.json","repair_report_sha256":digest(repair_report)}}})
    client = ModelClient(env)
    agent_traces = []
    try:
        for question,table,case_index in (
            ("What share of 2019 total net sales came from Cheese together with Cream and other?","sales",0),
            ("What share of 2019 total inventories was Processed poultry together with Prepared chicken?","stock",2)
        ):
            result = answer_with_function(graphs[table],question,client,repaired)
            answer = (result["execution"] or {}).get("answer")
            expected = cases[case_index]["expected_answer"]
            agent_traces.append({**result,"table":table,"expected_answer":expected,
                                 "passed":bool(answer and Decimal(answer["value"])==Decimal(expected))})
    finally:
        client.close()
    write_jsonl(OUT/"agent_traces.jsonl",agent_traces)
    save(OUT/"agent_evaluation.json",{"passed":sum(t["passed"] for t in agent_traces),"total":len(agent_traces)})
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

