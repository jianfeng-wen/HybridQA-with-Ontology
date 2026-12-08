"""Paired FIBO reranking over a fixed set of previously unused validation reports."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import evidence, sha, write_jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.observation_retrieval import candidate_graph, rank
from fibo_hybridqa.query_planner import PROMPT, answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import compact

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/fibo_qa_validation"


def audit_mappings(rows, graphs, sources, ontology):
    checked = []
    index = {table:{} for table in graphs}
    for row in rows:
        name = row["table"]
        locations, _ = compact(sources[name])
        anchors = [locations[key] for key in row["anchors"]]
        assert anchors[0]["text"].strip() == row["label"]
        if row["term"]:
            term, = [t for t in ontology["terms"] if t["iri"].endswith("/"+row["term"])]
            dimension, = [d for d in graphs[name]["dimensions"] if d["label"] == row["label"]
                          and d["kind"] == "category"]
            keys = {"iri","labels","definitions"}
            payload = {**{k:term[k] for k in keys},"purpose":row["purpose"],
                       "dimension_id":dimension["id"],"context_id":graphs[name]["context_id"],
                       "evidence":[{"source_id":a["source_id"],"quote":a["text"]} for a in anchors],
                       "review_origin":"source_checked_engineering_review","reason":row["reason"]}
            index[name].setdefault(dimension["id"],[]).append(payload)
            checked.append({**row,**payload,"status":"reference"})
        else:
            checked.append({**row,"status":"no_approved_reference",
                            "evidence":[{"source_id":a["source_id"],"quote":a["text"]} for a in anchors]})
    return index, checked


def main():
    case_file = ROOT/"configs/fibo_qa_validation_cases.json"
    mapping_file = ROOT/"configs/fibo_qa_validation_mappings.json"
    ontology_file = ROOT/"outputs/fibo_index_complete.json"
    profile = read(case_file)
    source_rows = {r["context_id"]:r for l in (OUT/"sources.jsonl").read_text(encoding="utf-8").splitlines()
                   if (r:=json.loads(l))}
    folder = {r["context_id"]:r["folder"] for r in read(OUT/"graphs/summary.json")["results"]
              if r["status"]=="success"}
    sources = {name:source_rows[cid] for name,cid in profile["tables"].items()}
    graphs = {name:read(OUT/"graphs"/folder[cid]/"observations.json") for name,cid in profile["tables"].items()}
    index, audit = audit_mappings(read(mapping_file),graphs,sources,read(ontology_file))
    save(OUT/"mapping_review.json",{"review_level":"engineering_source_review","items":audit})
    save(OUT/"sample_manifest.json",{"split":"dev","top_k":profile["top_k"],"tables":profile["tables"],
                                     "case_sha256":sha(case_file),"mappings_sha256":sha(mapping_file),
                                     "ontology_sha256":sha(ontology_file),
                                     "graph_sha256":{k:digest(v) for k,v in graphs.items()},
                                     "planner_prompt_sha256":digest(PROMPT),
                                     "question_ids":[x["id"] for x in profile["cases"]]})
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)
    arms = ("labels_text","labels_text_fibo")

    def solve(job):
        case, arm = job
        name = case["table"]
        graph = graphs[name]
        source = sources[name]
        refs = index[name] if arm == "labels_text_fibo" else None
        candidates = rank(graph,case["question"],refs,profile["top_k"],include_evidence=True)
        result = answer_question(candidate_graph(graph,candidates),case["question"],client)
        expected = set(case["cells"])
        full = {row["cell_id"] for row in graph["observations"]}
        by_rank = {c["cell_id"]:i+1 for i,c in enumerate(candidates) if c["cell_id"] in expected}
        execution = result["execution"] or {}
        answer = execution.get("answer") or {}
        actual_cells = [o["cell_id"] for o in execution.get("operands",[])]
        _, used = evidence(execution,source)
        loc, _ = compact(source)
        gold_paragraphs = {loc[key]["source_id"] for key in case.get("paragraphs",[])}
        answer_match = False
        if case["kind"] == "numeric" and answer.get("kind") == "numeric":
            answer_match = Decimal(answer["value"]) == Decimal(case["answer"])
        if case["kind"] == "text" and answer.get("kind") == "text":
            answer_match = case["answer"].casefold() in answer["value"].casefold()
        if case["kind"] == "list" and answer.get("kind") == "list":
            answer_match = sorted(answer["value"]) == sorted(case["answer"])
        selected = set(actual_cells) == expected
        paragraph_hit = bool(set(used) & gold_paragraphs) if gold_paragraphs else None
        coverage = expected <= full
        recalled = expected <= by_rank.keys()
        if not coverage:
            diagnosis = "graph_coverage"
        elif not recalled:
            diagnosis = "retrieval"
        elif case["kind"] == "list" and not answer_match:
            diagnosis = "operator_coverage"
        elif not selected:
            diagnosis = "planning_or_selection"
        elif paragraph_hit is False:
            diagnosis = "paragraph_evidence"
        elif not answer_match:
            diagnosis = (result["failure"] or {}).get("stage","answer_mismatch")
        else:
            diagnosis = None
        return {**result,"case_id":case["id"],"arm":arm,"group":case["group"],
                "candidates":candidates,"reference_cells":case["cells"],"reference_ranks":by_rank,
                "reference_answer":case["answer"],"reference_kind":case["kind"],
                "full_graph_coverage":coverage,"all_reference_recalled":recalled,"selected_cells":actual_cells,
                "evidence_match":selected,"reference_paragraphs":sorted(gold_paragraphs),"used_paragraphs":used,
                "paragraph_hit":paragraph_hit,"answer_match":answer_match,"diagnosis":diagnosis}
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            traces = list(pool.map(solve,[(c,arm) for c in profile["cases"] for arm in arms]))
    finally:
        client.close()
    write_jsonl(OUT/"traces.jsonl",traces)
    def counts(rows):
        return {"questions":len(rows),"full_graph_coverage":sum(r["full_graph_coverage"] for r in rows),
                "all_reference_recalled":sum(r["all_reference_recalled"] for r in rows),
                "recalled_reference_cells":sum(len(r["reference_ranks"]) for r in rows),
                "reference_cells":sum(len(r["reference_cells"]) for r in rows),
                "evidence_match":sum(r["evidence_match"] for r in rows),
                "answer_match":sum(r["answer_match"] for r in rows),
                "paragraph_hit":sum(r["paragraph_hit"] is True for r in rows),
                "paragraph_eligible":sum(r["paragraph_hit"] is not None for r in rows),
                "diagnoses":dict(Counter(r["diagnosis"] for r in rows if r["diagnosis"]))}
    grouped = {}
    for arm in arms:
        rows = [r for r in traces if r["arm"]==arm]
        grouped[arm] = {"overall":counts(rows),"by_group":{
            group:counts([r for r in rows if r["group"]==group]) for group in sorted({r["group"] for r in rows})}}
    paired = []
    for old,new in zip(traces[::2],traces[1::2],strict=True):
        def brief(row):
            return {k:row[k] for k in ("reference_ranks","all_reference_recalled","evidence_match","answer_match","diagnosis")}
        paired.append({"case_id":old["case_id"],"labels_text":brief(old),"labels_text_fibo":brief(new),
                       "candidate_set_changed":{c["cell_id"] for c in old["candidates"]} !=
                                               {c["cell_id"] for c in new["candidates"]},
                       "boost_applied":any(c["fibo_boost"]>0 for c in new["candidates"])})
    report = {"model":env["OPENAI_MODEL"],"top_k":profile["top_k"],"groups":grouped,"paired":paired}
    save(OUT/"evaluation.json",report)
    diagnose(traces, sources)
    print(json.dumps({arm:r["overall"] for arm,r in grouped.items()},ensure_ascii=False,indent=2))


def diagnose(traces, sources):
    """Retain fixed reference scores and verify an alternate evidence chain separately."""
    items = []
    for trace in traces:
        if not trace["diagnosis"]:
            continue
        record = {k:trace[k] for k in ("case_id","arm","diagnosis","reference_cells",
                                      "selected_cells","answer_match","failure")}
        record["alternate_evidence"] = None
        if trace["case_id"] == "segment_total" and trace["answer_match"]:
            execution = trace["execution"] or {}
            segments = {"r3c1","r4c1"}
            if ((execution.get("query") or {}).get("operation") == "sum"
                and set(trace["selected_cells"]) == segments):
                locations, _ = compact(sources["segments"])
                raw = [locations[key]["text"] for key in ("r3c1","r4c1","r5c1")]
                first, second, total = (Decimal(s.replace("$","").replace(",","").strip()) for s in raw)
                if first + second == total:
                    keys = ["r3c0","r3c1","r4c0","r4c1","r5c0","r5c1","p1"]
                    record["alternate_evidence"] = {
                        "status":"source_verified_after_run","operation":"sum","cells":["r3c1","r4c1"],
                        "reference_total_cell":"r5c1","source_values_millions":[str(first),str(second),str(total)],
                        "evidence":[{"source_id":locations[k]["source_id"],"quote":locations[k]["text"]}
                                    for k in keys]}
        items.append(record)
    save(OUT/"failure_diagnostics.json",{"items":items})


if __name__ == "__main__":
    main()

