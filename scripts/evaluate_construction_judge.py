"""Audit proposals, accept independently validated candidate graphs, and replay new list cases."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import write_jsonl
from evaluate_list_repair import same_list
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.construction_judge import apply, propose
from fibo_hybridqa.judge import observation_selector
from fibo_hybridqa.list_retrieval import enumerate_candidates, listing_graph
from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.query_planner import answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import build_record

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/"outputs/judge_construction"


def build(record,schema):
    rows, issues, rdf = build_record(record,schema)
    return {"context_id":record["context_id"],"observations":rows,
            "dimensions":record["interpretation"]["dimensions"]+issues["inferred_units"]+issues["text_metrics"],
            "decompositions":issues["decompositions"],"partitions":issues["partitions"]},issues,rdf


def row_map(graph):
    return {row["cell_id"]:row for row in graph["observations"]}


def selectors(graph, keys):
    rows = row_map(graph)
    labels = {d["id"]:d["label"] for d in graph["dimensions"]}
    return [observation_selector(rows[key],labels) for key in keys]


def deterministic_checks(before,after,plan,audit):
    old,new = row_map(before),row_map(after)
    changed = {c["cell_id"] for c in plan["changes"]}
    if old.keys() != new.keys() or not changed <= new.keys():
        raise ValueError("build_changed_observation_coverage")
    if any(old[key] != new[key] for key in old.keys()-changed):
        raise ValueError("non_target_observation_changed")
    for key in changed:
        preserved = ("id","reported_number","normalized_value","normalization_factor","currency","source_id")
        if any(old[key][field] != new[key][field] for field in preserved):
            raise ValueError("source_amount_or_unit_changed")
    replays = []
    for check in audit["reconciliations"]:
        keys = check["component_cells"]
        total_key = check["gross_total_cell"]
        total_query = {"operation":"lookup","selectors":selectors(before,[total_key])}
        prior = execute(before,total_query)
        now = execute(after,total_query)
        combined = execute(after,{"operation":"sum","selectors":selectors(after,keys)})
        listed = execute(after,{"operation":"list_observations","selectors":selectors(after,keys)})
        if (prior["status"] != "answered" or now["answer"] != prior["answer"]
            or combined["status"] != "answered" or not listed["answer"]
            or Decimal(combined["answer"]["value"]) != Decimal(prior["answer"]["value"])
            or {item["cell_id"] for item in listed["answer"]["value"]} != set(keys)):
            raise ValueError("list_sum_or_total_replay_failed")
        replays.append({"component_cells":keys,"gross_total_cell":total_key,
                        "before_total":prior,"after_total":now,"after_sum":combined,"after_list":listed})
    return replays


def guard_checks(record, plan):
    probe = []
    forged = deepcopy(plan)
    forged["layout"]["evidence"][0]["quote"] = "unsupported evidence"
    probe.append(("forged_evidence",record,forged,"layout_or_evidence_mismatch"))
    extra = deepcopy(plan)
    extra["changes"].append({**extra["changes"][0],"cell_id":f"r{plan['layout']['gross_row']+1}c1"})
    probe.append(("add_depreciation",record,extra,"component_set_mismatch"))
    drifted = deepcopy(record)
    drifted["source"]["paragraphs"][0]["text"] += " changed"
    probe.append(("source_changed",drifted,plan,"source_or_interpretation_changed"))
    changed_total = deepcopy(record)
    row, col = plan["layout"]["gross_row"],plan["layout"]["columns"][0]
    cell, = [c for c in changed_total["source"]["table"]["cells"] if (c["row"],c["column"]) == (row,col)]
    cell["raw_text"] = "999999999"
    rejected_plan = propose(changed_total)["plan"]
    probe.append(("gross_does_not_reconcile",changed_total,rejected_plan,"gross_amount_not_reconciled"))
    mixed = deepcopy(record)
    unit_from = next(d for d in mixed["interpretation"]["dimensions"] if d["kind"]=="unit")
    mixed["interpretation"]["dimensions"].append({**unit_from,"id":"probe_other_unit","label":"Probe alternative monetary unit"})
    cell, = [c for c in mixed["interpretation"]["cells"] if c["cell_id"]==plan["changes"][0]["cell_id"]]
    unit_ids = {d["id"] for d in mixed["interpretation"]["dimensions"] if d["kind"]=="unit"}
    cell["dimension_ids"] = [i for i in cell["dimension_ids"] if i not in unit_ids] + ["probe_other_unit"]
    probe.append(("mixed_units",mixed,propose(mixed)["plan"],"incompatible_period_unit_or_scope"))
    outcomes = []
    for name, test_record, test_plan, expected in probe:
        reason = None
        try:
            apply(test_record,test_plan)
        except ValueError as error:
            reason = str(error)
        outcomes.append({"probe":name,"expected":expected,"actual":reason,"passed":reason==expected})
    return outcomes


def main():
    base = OUT/"fresh/interpretation"
    schema = read(ROOT/"outputs/schema_hybrid_pilot/schema.json")
    proposals, decisions, replay_rows, accepted = [], [], [], {}
    checks = []
    for entry in read(base/"summary.json")["results"]:
        cid = entry["context_id"]
        if entry["status"]!="success":
            decisions.append({"context_id":cid,"status":"unavailable","reason":entry.get("validation_detail")})
            continue
        record = read(base/entry["file"])
        result = propose(record)
        proposals.append({"context_id":cid,**result})
        if result["status"]!="proposed":
            decisions.append({"context_id":cid,**result})
            continue
        plan = result["plan"]
        try:
            revised,audit = apply(record,plan)
            before,_,_ = build(record,schema)
            after,issues,rdf = build(revised,schema)
            replays = deterministic_checks(before,after,plan,audit)
        except ValueError as error:
            decisions.append({"context_id":cid,"status":"rejected","reason":str(error)})
            continue
        folder = OUT/"accepted"/Path(entry["file"]).parent
        folder.mkdir(parents=True,exist_ok=True)
        save(folder/"interpretation.json",revised)
        save(folder/"observations.json",after)
        save(folder/"issues.json",issues)
        rdf.serialize(folder/"graph.ttl",format="turtle")
        decisions.append({"context_id":cid,"status":"accepted_trial","reason":"source_binding_and_operator_replays_passed",
                          "folder":str(folder.relative_to(OUT)),**audit})
        replay_rows.extend({"context_id":cid,**r} for r in replays)
        accepted[cid] = (before,after)
        checks.extend({"context_id":cid,**r} for r in guard_checks(record,plan))

    prior = read(ROOT/"outputs/ppe_repair/replays.json")
    unknown = next(i for i in prior["items"] if i["case_id"]=="ppe_other_layout")
    raw_graph = read(ROOT/"outputs/ppe_repair/reported_only/observations.json")
    raw = execute(raw_graph,unknown["reported"]["query"])
    norm = execute(raw_graph,unknown["normalized_sum"]["query"])
    checks.append({"probe":"unknown_scale_preserved","expected":"reported_only_and_calculation_blocked",
                   "actual":"reported_only_and_calculation_blocked" if raw["answer"] and
                   (norm["failure"] or {}).get("code")=="normalization_scale_unknown" else "unexpected",
                   "passed":bool(raw["answer"] and (norm["failure"] or {}).get("code")=="normalization_scale_unknown")})
    save(OUT/"proposals.json",{"items":proposals})
    save(OUT/"decisions.json",{"items":decisions})
    save(OUT/"guard_checks.json",{"items":checks})
    write_jsonl(OUT/"replays.jsonl",replay_rows)

    cases = read(ROOT/"configs/construction_judge_cases.json")
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)
    def ask(job):
        case, version = job
        cid = case["context_id"]
        if cid not in accepted:
            return {"context_id":cid,"version":version,"answer_match":False,"failure":{"code":"no_accepted_graph"}}
        graph = accepted[cid][1 if version=="after" else 0]
        candidates, listing = enumerate_candidates(graph,case["question"],None,4)
        result = answer_question(listing_graph(graph,candidates,listing),case["question"],client)
        execution = result["execution"] or {}
        selected = {o["cell_id"] for o in execution.get("operands",[])}
        return {**result,"context_id":cid,"version":version,"reference_cells":case["cells"],
                "candidates":candidates,"listing":listing,"answer_match":same_list(execution.get("answer"),case["values"]),
                "evidence_match":selected==set(case["cells"])}
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(ask,[(case,version) for case in cases for version in ("before","after")]))
    finally:
        client.close()
    write_jsonl(OUT/"qa_traces.jsonl",outcomes)
    report = {"model":env["OPENAI_MODEL"],"case_sha256":digest(cases),
              "outcomes":dict(Counter(d["status"] for d in decisions)),
              "no_proposal_reasons":dict(Counter(d["reason"] for d in decisions if d["status"]=="no_proposal")),
              "guard_checks_passed":sum(c["passed"] for c in checks),"guard_checks":len(checks),
              "qa_answer_matches":{v:sum(a["answer_match"] for a in outcomes if a["version"]==v)
                                   for v in ("before","after")},"qa_cases":len(cases)}
    save(OUT/"evaluation.json",report)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if not all(check["passed"] for check in checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

