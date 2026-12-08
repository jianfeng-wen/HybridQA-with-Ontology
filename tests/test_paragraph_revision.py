import json

import pytest

from fibo_hybridqa.candidate.paragraph_evidence import answer_paragraphs, rank_paragraphs
from fibo_hybridqa.candidate.passage_runtime import ParagraphRuntime, should_try_paragraphs
from fibo_hybridqa.data import adapt_context


@pytest.fixture
def source():
    clean, _, _ = adapt_context({"table": {"uid": "text-control", "table": [["TABLE EXCLUDED"]]},
                                  "paragraphs": [
                                      {"uid": "other", "order": 1, "text": "Sales were stable."},
                                      {"uid": "debt", "order": 2, "text": "The debt was converted using interest rate swaps."},
                                      {"uid": "dup", "order": 3, "text": "aaa"},
                                  ], "questions": []}, "dev")
    return clean


class Model:
    def __init__(self, decision):
        self.decision = decision
        self.calls = 0

    def complete(self, prompt, packet):
        self.calls += 1
        assert "TABLE EXCLUDED" not in str(packet)
        assert set(packet) == {"question", "candidates", "output_schema"}
        return json.dumps(self.decision), {}, "stop"


def decision(paragraph="p1", quote="The debt was converted using interest rate swaps.", span="interest rate swaps"):
    return {"status": "answered", "excerpts": [{"candidate_id": paragraph, "quote": quote, "span": span}]}


def test_empty_graph_uses_original_passage_without_having_to_build_it(source):
    q = "How was the debt converted?"
    assert rank_paragraphs(q, source["paragraphs"])[0]["candidate_id"] == "p1"
    runtime = ParagraphRuntime.__new__(ParagraphRuntime)
    runtime.release_id = "fixture"
    runtime.fibo_index = {}
    runtime.manifest = {"top_k": 8}
    model = Model(decision())
    graph = {"context_id": source["context_id"], "observations": []}
    result = runtime.answer_candidate(graph, source, q, model)
    assert model.calls == 1
    assert result["graph_attempt"]["failure"]["code"] == "graph_empty"
    execution = result["execution"]
    assert execution["route"] == "paragraph_evidence"
    assert execution["answer"] == {"kind": "text", "value": "interest rate swaps"}
    item, = execution["steps"][0]["paragraph_selection"]["selected"]
    assert source["paragraphs"][1]["text"][item["start"]:item["end"]] == item["span"]


@pytest.mark.parametrize(("response", "code"), [
    (decision(paragraph="p99"), "unknown_paragraph_candidate"),
    (decision(span="invented wording"), "paragraph_span_not_unique"),
    (decision(paragraph="p2", quote="aa", span="aa"), "paragraph_span_not_unique"),
    ({"status": "insufficient_evidence", "excerpts": []}, "insufficient_paragraph_evidence"),
])
def test_invalid_or_unsupported_passages_do_not_become_answers(source, response, code):
    result = answer_paragraphs("How was the debt converted?", source, Model(response))
    assert result["answer"] is None
    assert result["failure"]["code"] == code


@pytest.mark.parametrize(("failure", "operation", "question"), [
    ("incompatible_scope", "difference", "What was the increase in financing cash flow?"),
    ("insufficient_information", "mean", "What was the average revenue?"),
    ("graph_empty", None, "Calculate the amount of revenue for 2018 and 2019."),
    ("ambiguous_observation", "lookup", "How much more were costs?"),
])
def test_boundaries_block_calculation_or_compatibility_failure(failure, operation, question):
    prior = {"execution": None, "failure": {"code": failure}, "plan": {"query": {"operation": operation}}}
    assert not should_try_paragraphs(prior, question)


def test_does_not_replace_a_graph_answer(source):
    previous = {"execution": {"answer": {"kind": "numeric", "value": "5"}}, "failure": None}
    runtime = ParagraphRuntime.__new__(ParagraphRuntime)
    model = Model(decision())
    result = runtime.extend_with_paragraphs(previous, source, "What was the amount?", model)
    assert result["execution"] == previous["execution"]
    assert not model.calls

