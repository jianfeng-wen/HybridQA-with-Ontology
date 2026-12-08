"""Validate restored monetary observations and evidence-backed footnote calculations."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values
from rdflib import Graph, Namespace, RDF, URIRef

from evaluate_planner import jsonl, numeric_reference
from evaluate_qa_pilot import score
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.query_planner import answer_question
from fibo_hybridqa.sales_pilot import read, save

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/footnote_qa"
CASES = [
    ("train:472e6515-b67f-401c-b7b7-2a3bf499a9d7", "regression", ["r2c2"]),
    ("train:71f35ae8-fd4a-4251-bf08-d4f9d22815aa", "regression", ["footnote:p3:2019"]),
    ("train:0aa035e4-f009-4067-9904-b7d249900f1f", "regression", ["r4c1","footnote:p3:2019"]),
    ("train:b21b7d73-a581-4e3f-8847-58280b20d59a", "regression", ["r14c2","footnote:p4:2018"]),
    ("train:89f44070-0740-42f3-88bb-fa108d0e54c2", "new_question", ["r14c3","footnote:p4:2017"]),
]
PROBES = [
    ("charge_lookup", "train:5f46a008-12b7-4c0d-b9e5-4b8e31cb0ba8",
     "How large was the combination-related charge included in deferred tax on overseas earnings in 2018?",
     ["footnote:p4:2018"], {"kind":"numeric","value":"15000000"}),
    ("missing_credit_year", "train:61f41f41-aea6-44ef-96cc-0fc960d24513",
     "How much of the available lines of credit was committed on December 31, 2018?",
     [], {"failure_code":"insufficient_information"}),
]


def main():
    contexts = {}
    for row in read(OUT / "graphs/summary.json")["results"]:
        folder = OUT / "graphs" / row["folder"]
        contexts[row["context_id"]] = read(folder / "observations.json")
        rdf = Graph().parse(folder / "graph.ttl")
        ns = Namespace("https://example.org/fibo-hybridqa/")
        for rule in contexts[row["context_id"]]["decompositions"]:
            assert any((x, ns.hasComponent, URIRef(rule["component"])) in rdf
                       for x in rdf.subjects(ns.hasWhole, URIRef(rule["whole"])))
            assert (URIRef(rule["component"]), RDF.type, ns.Observation) in rdf
    tax = contexts["train:5f46a008-12b7-4c0d-b9e5-4b8e31cb0ba8"]
    credit = contexts["train:61f41f41-aea6-44ef-96cc-0fc960d24513"]
    def by_cell(graph, cell):
        return next(o for o in graph["observations"] if o["cell_id"] == cell)
    def from_legacy(path, cell, expected):
        return Decimal(by_cell(read(OUT / path / "observations.json"),cell)["normalized_value"]) == Decimal(expected)
    checks = {
        "eur_header":by_cell(tax,"r2c2")["currency"] == "EUR" and Decimal(by_cell(tax,"r2c2")["normalized_value"]) == 985000000,
        "dollar_unspecified":by_cell(credit,"footnote:p3:2019")["currency"] is None,
        "legacy_thousands":from_legacy("regression_development/54260d5ec5ecc87c","r7c1","43000"),
        "legacy_millions":from_legacy("regression_evaluation/432924bd36561d14","r2c1","74500000"),
    }
    query = {"operation":"remainder","result_metric":"Uncommitted lines of credit","selectors":[
        {"metric":"Total available lines of credit","period":"2019"},
        {"metric":"Committed lines of credit","period":"2019"}
    ]}
    checks["linked_remainder"] = Decimal(execute(credit,query)["answer"]["value"]) == 206700000
    without_relation = execute({**credit,"decompositions":[]},query)
    checks["reject_unlinked_subtraction"] = without_relation["failure"]["code"] == "unverified_decomposition"
    reversed_query = {**query, "selectors":query["selectors"][::-1]}
    checks["reject_swapped_operands"] = execute(credit,reversed_query)["failure"]["code"] == "unverified_decomposition"
    used_query = {**query, "selectors":[query["selectors"][0],{"metric":"Used lines of credit","period":"2019"}]}
    checks["reject_used_as_committed"] = execute(credit,used_query)["failure"]["code"] == "unverified_decomposition"

    ids = {qid for qid, _, _ in CASES}
    questions = {q["id"]:q for q in jsonl(ROOT/"outputs/prepared/train/questions.jsonl") if q["id"] in ids}
    client = ModelClient(dotenv_values(ROOT/".env"))
    def run(row):
        question = questions[row[0]]
        return answer_question(contexts[question["context_id"]], question["question"], client)
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            answers = list(pool.map(run, CASES))
            probe_answers = list(pool.map(
                lambda row: answer_question(contexts[row[1]], row[2], client), PROBES
            ))
    finally:
        client.close()
    gold = {g["id"]:g["annotations"] for g in jsonl(ROOT/"outputs/prepared/train/supervision.jsonl") if g["id"] in ids}
    traces = []
    for (qid, group, cells), answer in zip(CASES, answers, strict=True):
        annotation = gold[qid]
        if qid.startswith("train:71f35ae8"):
            raw, = annotation["answer"]
            amount, scale = raw.rsplit(" ",1)
            annotation = {"answer":amount,"scale":scale}
        expected = numeric_reference(annotation)
        execution = answer["execution"] or {}
        operands = execution.get("operands", [])
        traced = [op["cell_id"] for op in operands]
        traces.append({**answer,"question_id":qid,"group":group,"reference_cells":cells,"expected":expected,
                       "evidence_match":traced == cells,"answer_match":score(execution,expected) if execution else False})
    for (case_id, _, _, cells, expected), answer in zip(PROBES, probe_answers, strict=True):
        execution = answer["execution"] or {}
        traced = [op["cell_id"] for op in execution.get("operands", [])]
        scored = execution if "kind" in expected else answer
        traces.append({**answer,"case_id":case_id,"question_id":None,"group":"source_probes",
                       "reference_cells":cells,"expected":expected,
                       "evidence_match":traced == cells,"answer_match":score(scored,expected)})
    with (OUT/"traces.jsonl").open("w",encoding="utf-8") as stream:
        for trace in traces:
            stream.write(json.dumps(trace,ensure_ascii=False)+"\n")
    groups = {}
    for group in ("regression","new_question","source_probes"):
        items = [trace for trace in traces if trace["group"] == group]
        groups[group] = {"cases":len(items),"evidence_match":sum(t["evidence_match"] for t in items),
                         "answer_match":sum(t["answer_match"] for t in items)}
    result = {"checks":checks,"groups":groups,"text_observations":sum(
        o.get("source_type") == "paragraph" for c in contexts.values() for o in c["observations"]),
        "failure_codes":dict(Counter(t["failure"]["code"] for t in traces if t["failure"]))}
    save(OUT/"evaluation.json",result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

