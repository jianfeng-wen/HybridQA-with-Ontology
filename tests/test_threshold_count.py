from decimal import Decimal

import pytest

from fibo_hybridqa.candidate.threshold_count import ThresholdCount, execute_threshold_count


def fixture():
    text = [["", "2019", "2018", "2019 vs 2018 % Change"],
            ["Decline", "90", "100", "-10%"], ["Boundary", "150", "100", "50%"],
            ["Increase", "151", "100", "51%"], ["Total", "391", "300", "30%"]]
    source = {"context_id": "example", "table": {"row_lengths": [4] * len(text), "cells": [
        {"id": f"r{r}c{c}", "row": r, "column": c, "raw_text": value}
        for r, row in enumerate(text) for c, value in enumerate(row)
    ]}, "paragraphs": []}
    graph = {"context_id": "example", "dimensions": [
        {"id": "m", "label": "% Change"}, {"id": "u", "unit_kind": "percent"},
    ], "observations": [
        {"id": f"o{r}", "cell_id": f"r{r}c3", "source_id": f"r{r}c3", "source_type": "table_cell",
         "raw_value": row[3], "normalization_factor": "0.01",
         "normalized_value": str(Decimal(row[3][:-1]) / 100), "bindings": {"metric": ["m"], "unit": ["u"]},
         "comparison_periods": {"status": "verified", "kind": "relative_change", "basis": "reported",
                                "header_locations": ["r0c3"], "comparison": {"year": "2019"},
                                "base": {"year": "2018"}}}
        for r, row in enumerate(text[1:], 1)
    ]}
    return graph, source


@pytest.mark.parametrize(("wording", "op", "target", "count"), [
    ("less than 50%", "lt", "50", "1"), ("at most 50%", "le", "50", "2"),
    ("at least −10%", "ge", "-10", "3"), ("below −10%", "lt", "-10", "0"),
])
def test_signed_inclusive_and_strict_thresholds_exclude_total(wording, op, target, count):
    graph, source = fixture()
    action = ThresholdCount(action="threshold_count", metric="% Change", operator=op, threshold_percent=target)
    result = execute_threshold_count(graph, graph, source, f"How many items had a change {wording}?", action)
    assert result["answer"]["value"] == count
    assert result["steps"][0]["excluded_rows"][0]["cell_id"] == "r4c3"
    assert result["steps"][0]["evaluated_rows"][0]["value"] == "-0.1"


def test_partial_graph_contains_no_provisional_count():
    graph, source = fixture()
    missing = {**graph, "observations": graph["observations"][1:]}
    action = ThresholdCount(action="threshold_count", metric="% Change", operator="lt", threshold_percent="50")
    question = "How many items had a change below 50%?"
    candidate_gap = execute_threshold_count(missing, graph, source, question, action)
    graph_gap = execute_threshold_count(missing, missing, source, question, action)
    assert candidate_gap["failure"]["code"] == "incomplete_threshold_candidates"
    assert graph_gap["failure"]["code"] == "incomplete_threshold_graph"
    assert candidate_gap["answer"] is graph_gap["answer"] is None
