import pytest

from fibo_hybridqa import restatement_headers as headers


@pytest.mark.parametrize("text", ["2018 (Restated)1", "(Restated)1 2018"])
def test_inline_restatement_has_the_same_year_and_footnote_in_either_order(text):
    assert headers.parse_header(text) == {"year": 2018, "footnote_id": "1", "basis": "restated"}


def test_restatement_candidate_rejects_negation():
    assert headers.parse_header("2018 (Not Restated)") is None


def test_metric_specific_footnote_cannot_establish_whole_column_scope():
    candidate = {"year": 2018, "footnote_id": "3"}
    loc = {"p0": {"text": "3 Restated following changes to staff costs only."}}
    result = headers.verify(loc, candidate, headers.CONTRACT)
    assert result["status"] == "unverified"
    assert result["reason"] == "footnote_scope_unverified"


def test_compact_header_can_use_an_explicit_column_footnote():
    parsed = headers.parse_header("2018 $’000 RESTATED3")
    loc = {"p6": {"text": "3 Restated due to retrospective adoption of new Accounting Standards."}}
    result = headers.verify(loc, parsed, headers.CONTRACT)
    assert (result["status"], result["paragraph"]) == ("column_verified", "p6")


def test_tool_view_uses_verified_year_for_localized_period_without_mutating_graph():
    label = "2019年（截至2019年3月31日止年度）"
    graph = {"dimensions": [{"id": "period", "kind": "period", "label": label}],
             "observations": [{"bindings": {"period": ["period"]},
                               "reporting_basis": {"verified_year": 2019}}]}
    assert headers.tool_view(graph)["dimensions"][0]["label"] == "2019"
    assert graph["dimensions"][0]["label"] == label
