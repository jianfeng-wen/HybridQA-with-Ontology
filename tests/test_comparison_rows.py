import pytest

from fibo_hybridqa.candidate.comparison_rows import comparison_view
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.table_interpretation import compact


@pytest.fixture
def example():
    source, _, _ = adapt_context({"table": {"uid": "comparison", "table": [
        ["", "2019", "2018"],
        ["Deferred income tax assets in relation to:", "", ""],
        ["Deferred revenue", "40.9", "40.0"],
        ["Total", "115.0", "120.7"],
        ["Deferred income tax liabilities in relation to:", "", ""],
        ["Deferred selling cost", "8.5", "8.5"],
        ["Total", "10.0", "11.0"],
    ]}, "paragraphs": [], "questions": []}, "dev")
    locations, _ = compact(source)
    dims = [{"id": year, "label": year, "evidence": [{"source": f"r0c{col}", "quote": year}]}
            for col, year in ((1, "2019"), (2, "2018"))]
    observations = []
    for row in (2, 3, 5, 6):
        for col, year in ((1, "2019"), (2, "2018")):
            key = f"r{row}c{col}"
            raw = locations[key]["text"]
            observations.append({"id": key, "cell_id": key, "source_type": "table_cell",
                                 "source_id": locations[key]["source_id"], "raw_value": raw,
                                 "normalized_value": raw, "normalization_factor": "1", "currency": None,
                                 "bindings": {"category": [], "metric": [], "period": [year], "unit": ["money"],
                                              "subject": [], "scope": []}})
    return {"context_id": source["context_id"], "observations": observations, "dimensions": dims}, source


@pytest.mark.parametrize(("question", "expected"), [
    ("What was the change in deferred revenue in 2019 from 2018?", ["r2c2", "r2c1"]),
    ("What was the percentage change in total deferred tax assets in 2019 from 2018?", ["r3c2", "r3c1"]),
])
def test_row_binding_uses_exact_line_or_qualified_total(example, question, expected):
    graph, source = example
    view, trace = comparison_view(graph, source, question)
    assert trace["status"] == "bound"
    assert trace["cells"] == expected
    assert {o["cell_id"] for o in view["observations"]} == set(expected)
    assert any(e["quote"] == "2019" for e in trace["evidence"])


@pytest.mark.parametrize("question", [
    "What was the change in deferred value in 2019 compared with 2018?",
    "What was the difference between deferred selling cost in 2019 and deferred revenue in 2018?",
])
def test_row_binding_keeps_ambiguity_for_multiple_lines(example, question):
    graph, source = example
    view, trace = comparison_view(graph, source, question)
    assert trace["status"] == "ambiguous_comparison_row"
    assert view == graph


def test_missing_requested_row_does_not_substitute_another_metric(example):
    graph, source = example
    graph["observations"] = [o for o in graph["observations"] if not o["cell_id"].startswith("r2c")]
    _, trace = comparison_view(graph, source, "What was the change in deferred revenue from 2018 to 2019?")
    assert trace["status"] == "comparison_row_operands_unavailable"


def test_matching_year_must_be_anchored_to_its_column(example):
    graph, source = example
    graph["dimensions"][0]["evidence"] = [{"source": "r0c2", "quote": "2019"}]
    _, trace = comparison_view(graph, source, "What was the change in deferred revenue from 2018 to 2019?")
    assert trace["status"] == "comparison_row_operands_unavailable"

