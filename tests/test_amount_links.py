import pytest

from fibo_hybridqa.candidate.amount_links import with_amount_links
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.table_interpretation import compact


def input_view(text, *, raw="101,355", fiscal_end="31 December 2019"):
    source, _, _ = adapt_context({"table": {"uid": "amount", "table": [
        ["", fiscal_end], ["RMB in millions", ""], ["Total revenue", raw],
    ]}, "paragraphs": [{"uid": "note", "order": 1, "text": text}], "questions": []}, "dev")
    loc, _ = compact(source)
    graph = {"context_id": source["context_id"], "dimensions": [
        {"id": "m", "label": "Revenue"}, {"id": "p", "label": fiscal_end, "evidence": []},
        {"id": "u", "label": "RMB in millions", "unit_kind": "money", "evidence": [{"source": "r1c0", "quote": "RMB in millions"}]},
    ], "observations": [{"id": "r2c1", "cell_id": "r2c1", "source_type": "table_cell", "source_id": loc["r2c1"]["source_id"],
                         "raw_value": raw, "currency": None, "normalization_factor": "1000000",
                         "normalized_value": str(int(raw.replace(",", "")) * 1000000),
                         "bindings": {"metric": ["m"], "period": ["p"], "unit": ["u"], "scope": []},
                         "text_links": [], "evidence": []}]}
    return graph, source


@pytest.mark.parametrize(("disclosed", "expect"), [("RMB101,355 million", "exact"), ("RMB101.4 billion", "rounded")])
def test_direct_amount_requires_verified_revenue_span(disclosed, expect):
    text = f"Revenues were {disclosed} for the year ended 31 December 2019."
    graph, source = input_view(text)
    result, events = with_amount_links(graph, source)
    link, = result["observations"][0]["text_links"]
    assert link["applicability"] == "direct"
    assert link["evidence"]["quote"] == text
    assert link["amount_alignment"]["match"] == expect
    assert result["observations"][0]["normalized_value"] == "101355000000"
    assert events[0]["kind"] == f"direct_{expect}"


@pytest.mark.parametrize("text", [
    "Revenues increased by RMB101.4 billion in 2019.",
    "Revenues were RMB101.4 billion for the year ended 31 March 2019.",
    "Revenues were RMB101.4 billion during the first six months of 2019.",
    "Revenues were RMB101.4 billion for domestic operations in 2019.",
    "Revenues were USD101.4 billion for the year ended 31 December 2019.",
    "Revenues were RMB101.3 billion for the year ended 31 December 2019.",
])
def test_rejects_wrong_amount_scope_period_or_measurement(text):
    graph, source = input_view(text)
    assert with_amount_links(graph, source) == (graph, [])

