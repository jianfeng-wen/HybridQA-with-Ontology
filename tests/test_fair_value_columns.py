from copy import deepcopy

import pytest

from fibo_hybridqa.candidate.fair_value_columns import select_question_role, with_column_roles
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.table_interpretation import compact


@pytest.fixture
def example():
    source, _, _ = adapt_context({"table": {"uid": "test", "table": [
        ["Recurring Fair Value Measurements", "Level 1", "Significant Observable Inputs (Level 2)",
         "Level 3", "Total Fair Value", "Carrying Amount"],
        ["Money market funds", "100", "—", "—", "100", "98"],
    ]}, "paragraphs": [], "questions": []}, "dev")
    locations, _ = compact(source)
    dimensions = [{"id": "metric", "label": "Fair value"}, {"id": "scope", "label": "Recurring Fair Value Measurements"}]
    observations = [{"id": key, "cell_id": key, "source_type": "table_cell", "source_id": locations[key]["source_id"],
                     "raw_value": locations[key]["text"], "normalized_value": locations[key]["text"],
                     "bindings": {"metric": ["metric"], "scope": ["scope"], "period": [], "unit": [],
                                  "category": [], "subject": []}} for key in ("r1c1", "r1c4", "r1c5")]
    return {"context_id": source["context_id"], "observations": observations, "dimensions": dimensions}, source


def test_equal_values_in_distinct_columns_preserve_role_and_scope(example):
    graph, source = example
    revised, audit = with_column_roles(graph, source)
    assert audit["status"] == "bound"
    assert [row["role"] for row in audit["bindings"]] == ["level_1", "total"]
    assert [r["bindings"] for r in graph["observations"]] == [r["bindings"] for r in revised["observations"]]
    for question, expected in (("What is the total fair value?", "r1c4"), ("What is the Level 1 fair value?", "r1c1")):
        filtered, metadata = select_question_role(revised, question)
        assert metadata["candidate_cells"] == [expected]
        assert filtered["observations"][0]["raw_value"] == "100"
    assert "column_role_id" not in revised["observations"][2]


def test_column_selection_rejects_missing_values_and_skips_multi_role_questions(example):
    graph, source = example
    revised, _ = with_column_roles(graph, source)
    empty, trace = select_question_role(revised, "How much was the Level 2 fair value?")
    assert not empty["observations"]
    assert trace["requested_role"] == "level_2"
    assert select_question_role(revised, "What is Level 1 input?") == (revised, None)
    assert select_question_role(revised, "What is the change between Level 1 and Level 2?") == (revised, None)


def test_generic_total_requires_local_fair_value_context(example):
    graph, source = example
    other = deepcopy(source)
    other["table"]["cells"][4]["raw_text"] = "Total"
    unchanged, audit = with_column_roles(graph, other)
    assert unchanged == graph
    assert audit["status"] == "no_supported_header"
    other["paragraphs"] = [{"id": "p", "text": "The table describes fair value by hierarchy level."}]
    changed, _ = with_column_roles(graph, other)
    assert changed["column_roles"][-1]["header"]["quote"] == "Total"

