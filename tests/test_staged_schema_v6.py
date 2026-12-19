from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import study_staged_schema_v6

    return study_staged_schema_v6


PLAN = {
    "subject": 1,
    "season": 0,
    "measure": 2,
    "record_class": "Record",
    "measurement": "goals",
    "output_property": "nickname",
}


def row(season, player, links, value):
    return {
        j: {"id": f"{season}:{j}", "raw_text": text, "links": links if j == 1 else []}
        for j, text in enumerate((season, player, value))
    }


def test_joint_scorers_refute_two_apparently_unique_keys(study):
    rows = [row("A", "Lee Smith", ["a", "b"], "4"), row("B", "Lee", ["a"], "5")]
    candidates = study.profiles(rows, PLAN)
    assert all(not c["physical_rows"]["collision_pairs"] for c in candidates)
    assert [c["linked_mentions"]["collision_pairs"] for c in candidates] == [1, 1, 0]
    assert [c["key_id"] for c in candidates if not c["falsified"]] == ["K2"]
    assert candidates[2]["paths"] == [["scorer", "personName"], ["season"]]


def test_missing_names_and_unlinked_rows(study):
    keys = study.profiles([row("A", "", [], "4")], dict(PLAN, season=None))
    assert len(keys) == 1 and keys[0]["falsified"] and keys[0]["unlinked_rows"] == 1


def test_unique_row_and_reciprocal_page_required(study):
    rows = [row("A", "Lee", ["a"], "17")]
    page = {
        "kind": "linked_passage",
        "wiki_id": "a",
        "id": "p",
        "linked_cells": ["A:1"],
        "text": "Lee played.",
    }
    _, quotes = study.select(rows, PLAN, "17", [page])
    assert quotes == [{"source_id": "p", "quote": "Lee played."}]
    with pytest.raises(ValueError, match="reciprocal"):
        study.select(rows, PLAN, "17", [dict(page, linked_cells=["B:1"])])
    with pytest.raises(ValueError, match="exact measure"):
        study.select(rows + rows, PLAN, "17", [page])
    with pytest.raises(ValueError, match="reciprocal"):
        study.select([row("A", "Lee Smith", ["a", "b"], "17")], PLAN, "17", [page])


def test_binding_rejects_number_wrong_key_and_unquoted_value(study):
    keys = [{"key_id": "K0", "falsified": True}, {"key_id": "K1", "falsified": False}]
    value = {"key_candidate": "K1", "key_reason": "scope", "sentence": 0, "phrase": "Lion"}
    sentences = [{"quote": "Nicknamed Lion."}]
    assert study.binding(value, keys, sentences) == value
    for change in (
        {"key_candidate": 1},
        {"key_candidate": "K0"},
        {"key_candidate": "K2"},
        {"sentence": -1},
        {"phrase": "Tiger"},
        {"phrase": None},
    ):
        with pytest.raises(ValueError):
            study.binding(dict(value, **change), keys, sentences)


def test_compile_has_no_promoted_keys(study):
    headers = row("header", "Player", [], "Goals")
    headers[0]["raw_text"] = "Season"
    material = {c["id"]: c["raw_text"] for c in headers.values()}
    schema = study.compile_schema(
        PLAN, headers, {"source_id": "p", "quote": "Nicknamed Lion."}, {**material, "p": "Nicknamed Lion."}
    )
    assert all(not cls["primary_key"] for cls in schema["classes"])
    assert {p["id"] for p in schema["data_properties"]} == {"season", "goals", "personName", "nickname"}
    with pytest.raises(ValueError):
        study.columns(dict(PLAN, subject=2), headers)
