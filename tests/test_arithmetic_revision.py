from copy import deepcopy

import pytest

from fibo_hybridqa.candidate.arithmetic import execute_annual_revenue, with_revenue_partitions
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.qa_operators import Query
from fibo_hybridqa.table_interpretation import compact


@pytest.fixture
def revenue():
    source, _, _ = adapt_context({
        "table": {"uid": "annual-revenue", "table": [
            ["", "Years Ended December 31,", ""],
            ["", "2019", "2018"],
            ["Revenue:", "", ""],
            ["Subscriptions", "6", "7"],
            ["Services", "2", "3"],
            ["Total revenue", "8", "10"],
        ]}, "paragraphs": [], "questions": [],
    }, "dev")
    locations, _ = compact(source)
    dimensions = [{"id": key, "label": label, "unit_kind": unit} for key, label, unit in [
        ("revenue", "Revenue", None), ("2019", "2019", None), ("2018", "2018", None),
        ("usd", "US dollars", "money"), ("sub", "Subscriptions", None),
        ("svc", "Services", None), ("total", "Total revenue", None),
    ]]
    rows = []
    for r, category in [(3, "sub"), (4, "svc"), (5, "total")]:
        for col, period in [(1, "2019"), (2, "2018")]:
            key = f"r{r}c{col}"
            raw = locations[key]["text"]
            rows.append({"id": key, "cell_id": key, "source_type": "table_cell", "currency": "USD",
                         "source_id": locations[key]["source_id"], "raw_value": raw,
                         "normalized_value": raw, "normalization_factor": "1", "evidence": [],
                         "bindings": {"metric": ["revenue"], "period": [period], "unit": ["usd"],
                                      "category": [category], "subject": [], "scope": []}})
    graph = {"context_id": source["context_id"], "observations": rows, "dimensions": dimensions, "partitions": []}
    return source, graph


def test_annual_revenue_sum_requires_explicit_annual_headers_and_same_row(revenue):
    source, graph = revenue
    selectors = [{"metric": "Revenue", "category": "Total revenue", "period": year} for year in ("2019", "2018")]
    query = Query(operation="sum", selectors=selectors)
    question = "What was the total revenue in both 2018 and 2019?"
    result = execute_annual_revenue(graph, source, question, query)
    assert result["answer"]["value"] == "18"
    assert len(result["steps"][-1]["evidence"]) == 6

    changed_source = deepcopy(source)
    changed_source["table"]["cells"][1]["raw_text"] = "As of December 31"
    assert execute_annual_revenue(graph, changed_source, question, query)["failure"]["code"] == "incompatible_period"
    assert execute_annual_revenue(graph, source, "What was total revenue in 2019?", query)["answer"] is None
    assert execute_annual_revenue(
        graph, source, question, Query(operation="sum", selectors=[selectors[0], {**selectors[1], "category": "Services"}])
    )["answer"] is None


def test_revenue_partition_requires_source_reconciliation_and_complete_detail(revenue):
    source, graph = revenue
    expanded = with_revenue_partitions(graph, source)
    assert [(p["whole"], p["members"]) for p in expanded["partitions"]] == [
        ("r5c1", ["r3c1", "r4c1"]), ("r5c2", ["r3c2", "r4c2"])]
    assert graph["partitions"] == []
    for key in ("r4c1", "r5c1"):
        changed = deepcopy(source)
        cell, = [c for c in changed["table"]["cells"] if f"r{c['row']}c{c['column']}" == key]
        cell["raw_text"] = ""
        assert {p["whole"] for p in with_revenue_partitions(graph, changed)["partitions"]} == {"r5c2"}

    changed = deepcopy(graph)
    changed["observations"][0]["bindings"]["scope"] = ["different"]
    assert {p["whole"] for p in with_revenue_partitions(changed, source)["partitions"]} == {"r5c2"}

