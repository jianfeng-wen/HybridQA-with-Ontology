from fibo_hybridqa.candidate.component_groups import execute_components, question_groups, with_component_groups


def fixture(rows):
    table = [["", "2019", "2018"], *rows]
    return {"context_id": "report", "observations": [{"cell_id": "r1c1"}]}, {
        "context_id": "report", "table": {
            "row_lengths": [len(row) for row in table],
            "cells": [{"id": f"r{r}c{c}", "row": r, "column": c, "raw_text": value}
                      for r, row in enumerate(table) for c, value in enumerate(row)],
        }, "paragraphs": [],
    }


def test_component_names_are_source_backed_and_no_missing_amount_is_counted_as_zero():
    graph, source = fixture([["Opening amount", "10", "12"], ["Reduction", "—", "(2)"],
                             ["Total balance", "10", "10"]])
    augmented = with_component_groups(graph, source)
    groups = question_groups(augmented, "What are the components of total balance?")
    answer = execute_components(groups, "components_r3")
    assert answer["answer"]["value"] == ["Opening amount", "Reduction"]
    assert [e["location"] for e in answer["citations"]][:2] == ["r1c0", "r2c0"]
    assert {e["location"] for e in groups[0]["reconciliation"]} == {"r0c2", "r1c2", "r2c2", "r3c2"}
    assert question_groups(augmented, "What was the total balance in 2018?") == []


def test_component_tool_rejects_ambiguous_sums_or_disagreeing_years():
    for rows in (
        [["Zero", "0", "0"], ["A", "2", "3"], ["B", "4", "4"], ["Total balance", "6", "7"]],
        [["A", "2", "3"], ["B", "4", "4"], ["Total balance", "6", "8"]],
    ):
        graph, source = fixture(rows)
        groups = question_groups(with_component_groups(graph, source), "What are the components of total balance?")
        assert execute_components(groups, "components_r3")["failure"]["code"] == "component_group_not_unique"
