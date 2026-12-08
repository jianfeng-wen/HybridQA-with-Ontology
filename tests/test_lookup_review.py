import json

import pytest

from fibo_hybridqa.candidate.lookup_review import review_lookup
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.table_interpretation import compact

QUOTE = ("Total depreciation expense on property and equipment was $2.5 million, $2.6 million, "
         "and $2.4 million during fiscal 2019, 2018 and 2017, respectively.")
QUESTION = "What was the depreciation amount in 2019?"


@pytest.fixture
def case():
    source, _, _ = adapt_context({"table": {"uid": "review", "table": [
        ["", "2019"], ["Accumulated depreciation and amortization", "(20,188)"],
    ]}, "paragraphs": [{"uid": "expense", "order": 1, "text": QUOTE}], "questions": []}, "dev")
    locations, _ = compact(source)
    execution = {"route": "native_operator", "answer": {"kind": "numeric", "unit": "money", "value": "-20188000"},
                 "operands": [{"cell_id": "r1c1", "source_type": "table_cell",
                               "evidence": [{"source_id": locations[k]["source_id"], "quote": locations[k]["text"]}
                                            for k in ("r1c0", "r1c1", "r0c1")]}]}
    prior = {"context_id": source["context_id"], "execution": execution, "failure": None,
             "plan": {"query": {"operation": "lookup", "selectors": [{"metric": "Accumulated depreciation"}]}}}
    return prior, source


class Model:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def complete(self, prompt, packet):
        self.calls += 1
        assert {"location": "r1c0", "quote": "Accumulated depreciation and amortization"} in packet["table_labels"]
        assert not any(row["location"] == "r1c1" for row in packet["table_labels"])
        return json.dumps(self.response), {}, "stop"


def replacement(**overrides):
    return {"status": "replace", "reason": "The row shows a balance and the paragraph specifies an expense.",
            "replacement": {"mismatch": "measurement_basis", "table_location": "r1c0",
                            "table_quote": "Accumulated depreciation and amortization",
                            "paragraph_id": "p0", "paragraph_quote": QUOTE, "answer_span": "$2.5 million", **overrides}}


def test_review_replaces_only_with_source_supported_amount(case):
    prior, source = case
    reply = review_lookup(prior, source, QUESTION, Model(replacement()))
    assert reply["execution"]["answer"]["value"] == "$2.5 million"
    selected = reply["lookup_review"]["selected"]
    assert QUOTE[selected["start"]:selected["end"]] == selected["span"]
    assert reply["graph_attempt"]["execution"] == prior["execution"]


@pytest.mark.parametrize(("overrides", "reason"), [
    ({"table_location": "r1c1"}, "unsupported_table_mismatch"),
    ({"table_quote": "Invented label"}, "unsupported_table_mismatch"),
    ({"answer_span": "$2.6 million"}, "unverified_respective_amount"),
    ({"answer_span": "$2.5"}, "unverified_monetary_amount"),
    ({"paragraph_quote": "Total depreciation expense was $2.5 million."}, "unsupported_paragraph_quote"),
])
def test_review_keeps_baseline_if_proof_fails(case, overrides, reason):
    prior, source = case
    reply = review_lookup(prior, source, QUESTION, Model(replacement(**overrides)))
    assert reply["execution"] == prior["execution"]
    assert reply["lookup_review"]["reason"] == reason


def test_explicit_table_lookup_and_calculation_skip_review(case):
    prior, source = case
    model = Model(replacement())
    assert review_lookup(prior, source, "What amount is shown in the table for depreciation?", model) == prior
    prior["plan"]["query"]["operation"] = "difference"
    assert review_lookup(prior, source, QUESTION, model) == prior
    assert model.calls == 0

