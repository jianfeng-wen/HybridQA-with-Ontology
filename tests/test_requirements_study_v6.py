from copy import deepcopy

import pytest

from fibo_hybridqa.requirement_paths_v6 import check_paths, select_connected
from fibo_hybridqa.requirements_study_v6 import (
    grade_rows,
    key_evidence,
    specification,
    with_headers,
)
from fibo_hybridqa.sequential_schema_v4 import source_material


def source():
    cells = [
        {"id": f"c{i}{j}", "row": i, "column": j, "raw_text": v, "links": []}
        for i, row in enumerate([["Team", "Name", "Name"], ["A", "Mary", "John"], ["A", "Ann", "-"]])
        for j, v in enumerate(row)
    ]
    return {
        "context_id": "doc",
        "split": "train",
        "table": {"title": "Football", "url": "url", "header_rows": [0], "cells": cells},
        "paragraphs": [
            {"id": "p", "source_uid": "x", "kind": "linked_passage", "text": "Mary was a manager."}
        ],
    }


def test_header_view_preserves_order_duplicate_labels_and_evidence():
    raw = source()
    saved = deepcopy(raw)
    view = with_headers(raw)
    assert raw == saved
    assert source_material(raw) == source_material(view)
    assert (
        view["table"]["cells"][4]["column_headers"]
        == view["table"]["cells"][5]["column_headers"]
        == ["Name"]
    )
    assert view["table"]["cells"][4]["id"] != view["table"]["cells"][5]["id"]
    assert with_headers(view) == view
    raw["table"]["header_rows"] = [0, 1]
    raw["table"]["cells"].pop(5)
    assert with_headers(raw)["table"]["cells"][-1]["column_headers"] == ["Name", None]


def test_reject_duplicate_positions():
    raw = source()
    raw["table"]["cells"].append(dict(raw["table"]["cells"][-1], id="extra"))
    with pytest.raises(ValueError, match="Ambiguous"):
        with_headers(raw)


def test_orsd_retains_grounding_and_rejects_test_material():
    raw = source()
    raw["gold"] = "not visible"
    doc = specification({3: ("Which manager?", raw)}, [3])
    assert "not visible" not in str(doc)
    assert doc["glossary"]["name"] == [[3, 1], [3, 2]]
    assert doc["source_index"][3]["passage"] == "p"
    assert doc["source_index"][3]["columns"][1] == "c01"
    assert doc["competency_tasks"][0]["columns"][0]["distinct"] == 1
    with pytest.raises(ValueError, match="distinct"):
        specification({3: ("Q", raw)}, [3, 3])
    raw["split"] = "test"
    with pytest.raises(ValueError, match="training"):
        specification({3: ("Q", raw)}, [3])


def test_table_key_cannot_hide_missing_cells():
    raw = source()
    assert key_evidence(raw, [0])["collision_pairs"] == 1
    assert key_evidence(raw, [1])["status"] == "locally_unique"
    assert key_evidence(raw, [1, 2])["unbound"] == 1
    for key in ([], [0, 0], [9]):
        assert key_evidence(raw, key)["status"] == "invalid_or_abstained"


def test_copied_text_needs_the_right_column_and_unique_row():
    p = {"row": 1, "first": "Mary", "first_column": 2, "second": "John", "second_column": 2}
    q = {"row": 2, "first": "Ann", "first_column": 1, "second": "", "second_column": 2}
    assert [c["exact"] for c in grade_rows(source()["table"], [p, q], (1, 2))["checks"]] == [
        False,
        True,
        True,
        True,
    ]
    result = grade_rows(source()["table"], [p, p, q], (1, 2))
    assert result["invalid_rows"] == 2
    assert sum(x["exact"] for x in result["checks"]) == 2


def test_connected_proof_must_include_anchor_and_cannot_join_literal_names():
    a = {"id": "one", "subject": "club", "value": "a"}
    b = {"id": "two", "subject": "person", "value": "a"}
    link = {"id": "link", "subject": "person", "object": "club"}
    options = {"a": [a], "b": [b]}
    assert select_connected(options, None) is None
    options["link"] = [link]
    assert set(select_connected(options, {"two"})) == {"one", "two", "link"}
    assert select_connected(options, {"unrelated"}) is None


def test_check_path_requires_each_predicate_and_keeps_header_matches_separate():
    schema = {
        "classes": [{"id": "Person", "label": "Person"}],
        "object_properties": [{"id": "manages", "label": "manages", "domain": "Person", "range": "Team"}],
        "data_properties": [{"id": "name", "label": "name", "domain": "Person", "datatype": "string"}],
    }
    graph = {
        "entities": [],
        "object_facts": [],
        "data_facts": [
            {
                "subject": "p",
                "id": "f",
                "predicate": "name",
                "value": "Mary",
                "evidence": [{"source_id": "c11", "quote": "Mary"}],
            }
        ],
    }
    check = {
        "requirement_id": "n",
        "status": "covered",
        "schema_ids": ["manages", "name"],
        "realization": "predicate_path",
    }
    need = {"id": "n", "required": True, "evidence": [{"source_id": "c01", "quote": "Name"}]}

    def trace():
        return check_paths(source(), schema, graph, {"needs": [need]}, [check])[0]

    assert trace()["missing"] == ["manages"]
    graph["object_facts"].append(
        {
            "id": "g",
            "subject": "other",
            "predicate": "manages",
            "object": "club",
            "evidence": [{"source_id": "c10", "quote": "A"}],
        }
    )
    assert trace()["state"] == "disconnected"
    graph["object_facts"][0]["subject"] = "p"
    assert trace()["state"] == "header_anchor"
    need["evidence"][0]["source_id"] = "c02"
    assert trace()["state"] == "unanchored"
    need["evidence"] = [{"source_id": "c11", "quote": "Mary"}]
    assert trace()["state"] == "exact_anchor"
    need["evidence"][0]["quote"] = "invented"
    with pytest.raises(ValueError, match="Unverified"):
        trace()
