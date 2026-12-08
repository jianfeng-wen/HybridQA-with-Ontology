import json
import pytest
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.semantics import inspect_value, profile
from fibo_hybridqa.alignment import analyze, CandidateRetriever


def source():
    raw={"table":{"uid":"t","table":[["","2019 %","2018 %"],["Discount rate","2.3","2.5"],["Footnote2","—", "(1,200)"]]},"paragraphs":[{"uid":"p","order":1,"text":"Values in million dollars; rates in percent."}],"questions":[]}
    return adapt_context(raw,"train")[0]


def test_surface_numbers_missing_and_footnotes():
    assert inspect_value("(1,200)")["numeric_value"] == "-1200"
    assert inspect_value("2.9%")["numeric_value"] == "2.9"
    assert inspect_value("—")["numeric_value"] is None
    assert inspect_value("0")["numeric_value"] == "0"
    assert inspect_value("2.9¹")["kind"] == "text"
    assert inspect_value("1,23")["kind"] == "text"


def test_structure_evidence_and_unit_ambiguity():
    item=profile(source())
    header=item["structure_hypotheses"][0]
    assert header["role"] == "period_header_candidate"
    assert len(header["evidence_ids"]) == 2
    assert item["alignment_mentions"][0]["text"] == "Discount rate"
    assert item["paragraph_unit_hints"]
    for hint in item["paragraph_unit_hints"]:
        assert hint["scope"] == "unresolved"
        assert item["paragraphs"][0]["text"][hint["start"]:hint["end"]] == hint["text"]
    s=source();s["table"]["cells"]=s["table"]["cells"][3:]
    assert not any(x["role"] == "period_header_candidate" for x in profile(s)["structure_hypotheses"])


def test_candidates_are_pending_and_partial_index_propagates(tmp_path):
    idx=tmp_path/"index.json"
    idx.write_text(json.dumps({"closure_complete":False,"unresolved_imports":["https://missing/"],"terms":[{"iri":"https://x/DiscountRate","labels":["discount rate"],"kinds":["class"],"definitions":["example"],"parents":[],"domains":[],"ranges":[],"source_files":[]}]}))
    retriever=CandidateRetriever(idx)
    assert retriever.retrieve("discount rate")[0]["lexical_score"] == 100
    assert retriever.retrieve("unrelated concept") == []
    src=tmp_path/"sources.jsonl";src.write_text(json.dumps(source()))
    out=tmp_path/"analysis"
    result=analyze(src,idx,out,1)
    assert not result["index_closure_complete"]
    assert result["counts"]["accepted_mappings"] == 0
    rows=[json.loads(x) for x in (out/"alignment_review.jsonl").read_text().splitlines()]
    assert rows[0]["selected_iri"] is None
    assert rows[0]["candidates"][0]["review_status"] == "pending"
    with pytest.raises(FileExistsError):analyze(src,idx,out,1)
