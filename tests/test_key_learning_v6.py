from copy import deepcopy
from itertools import combinations

import pytest

from fibo_hybridqa.key_learning_v6 import (
    confirmed_aliases,
    date_value,
    discover,
    evidence_scores,
    learn_mentions,
    metrics,
    minimal_sets,
    profile,
    remap_direct,
    revision_history,
)


@pytest.fixture
def solver():
    pytest.importorskip("pysat.examples.hitman")


def test_minimum_hitting_sets_include_larger_minimal_solutions(solver):
    for conflicts in [
        [{"a", "b"}, {"a", "c"}],
        [{"a"}, {"b"}, {"c"}, {"d"}],
        [{"a", "b"}, {"b", "c"}, {"a", "c"}],
        [set()],
        [],
    ]:
        expected = []
        for size in range(1, 4):
            for fields in combinations("abcd", size):
                if (
                    conflicts
                    and all(set(fields) & s for s in conflicts)
                    and not any(set(k) <= set(fields) for k in expected)
                ):
                    expected.append(list(fields))
        assert minimal_sets(conflicts) == expected


def test_local_scope_and_missing(solver):
    batch = [{"x": "a", "y": "1"}, {"x": "b", "y": "1"}, {"x": "a", "y": "2"}]
    assert discover({1: batch, 2: batch}, ["x", "y"]) == [["x", "y"]]
    assert discover({1: batch}, ["x", "y"], base=["y"]) == [["y", "x"]]
    assert not discover({1: batch + batch}, ["x", "y"])
    assert not discover({1: batch + [{"x": "c"}]}, ["x", "y"])
    assert not discover({1: batch[:1]}, ["x", "y"])
    assert metrics({1: batch + [{}, {}]}, ["x"])["collision_pairs"] == 1


def test_later_collision_can_extend_an_initial_key(solver):
    batches = {
        2: [{"item": "a", "day": 1}, {"item": "a", "day": 2}],
        1: [{"item": "a", "day": 1}, {"item": "b", "day": 1}],
        3: [{"item": "z"}],
    }
    history = revision_history(batches, ["item", "day"])
    assert [h["minimal"] for h in history] == [[["item"]], [["day", "item"]], []]
    assert history[1]["rejected"][0]["stats"]["collision_pairs"] == 1
    assert history[2]["rejected"][0]["stats"]["unbound"] == 1


def test_coverage_loss_and_measure_flags(solver):
    schema = {
        "classes": [{"id": "Entry", "primary_key": [["item"]]}],
        "object_properties": [],
        "data_properties": [
            {
                "id": k,
                "domain": "Entry",
                "numeric_role": "quantity" if k == "amount" else None,
            }
            for k in ("item", "amount", "day")
        ],
    }
    g = {"entities": [], "object_facts": [], "data_facts": []}
    for i, row in enumerate([("a", "1", "May"), ("a", "2", "June"), ("b", "3", None)]):
        g["entities"].append({"id": str(i), "class_id": "Entry"})
        for k, v in zip(("item", "amount", "day"), row):
            if v:
                g["data_facts"].append({"id": k + str(i), "subject": str(i), "predicate": k, "value": v})
    r = profile(schema, {1: g})["Entry"]
    assert not r["non_measure_minimal"]
    assert {o["key"][-1]: o["flags"] for o in r["refinements"]} == {
        "day": ["coverage_loss"],
        "amount": ["measure"],
    }


def test_link_evidence_is_a_label_and_repeated_names_are_not_independent(solver):
    def row(i, name, city, cap, page):
        return {
            "context": "A",
            "id": i,
            "wiki": page,
            "body": page,
            "fields": {"name": name, "city": city, "capacity": cap},
        }

    records = [
        row(1, "Park", "North", 5, "n"),
        row(2, "Park", "South", 6, "s"),
        row(3, "Park", "North", 7, "n"),
        row(4, "Field", "North", 8, "f"),
        row(5, "Unknown", "North", 2, None),
    ]
    assert learn_mentions(records, ["name", "city", "capacity"]) == [["city", "name"]]
    assert evidence_scores(records, ["name"])["local_collision_pairs"] == 2
    assert evidence_scores(records, ["name", "capacity"])["local_split_pairs"] == 1
    assert evidence_scores(records, ["name", "city"])["scored"] == 4
    with pytest.raises(ValueError):
        learn_mentions(records, ["wiki"])
    with pytest.raises(ValueError):
        evidence_scores(records, ["context"])


def test_alias_must_be_anchored_and_unambiguous():
    page = {
        "id": "p",
        "wiki_id": "w",
        "linked_cells": ["c"],
        "kind": "linked_passage",
        "text": "Jane Doe is a player.",
    }
    cell = {"id": "c", "links": ["w"], "raw_text": "Jane"}
    fact = {
        "subject": "person",
        "predicate": "name",
        "value": "Jane Doe",
        "evidence": [{"source_id": "p", "quote": "Jane Doe"}],
    }
    g = {"data_facts": [fact]}
    assert confirmed_aliases([cell], [page], g, "name")["jane"]["name"] == "Jane Doe"
    assert not confirmed_aliases([cell, dict(cell, id="other")], [page], g, "name")
    assert not confirmed_aliases([cell], [dict(page, linked_cells=[])], g, "name")
    assert not confirmed_aliases(
        [cell], [page], {"data_facts": [fact, dict(fact, subject="other")]}, "name"
    )


def test_key_migration_preserves_references_and_rejects_collapses():
    g = {
        "entities": [
            {"id": e, "class_id": c} for e, c in [("p", "Person"), ("x", "Event"), ("y", "Event")]
        ],
        "object_facts": [
            {
                "subject": e,
                "predicate": "player",
                "object": "p",
                "id": "link" + e,
                "evidence": [],
            }
            for e in "xy"
        ],
        "data_facts": [
            {
                "subject": e,
                "predicate": "day",
                "value": e,
                "id": "date" + e,
                "evidence": [],
            }
            for e in "xy"
        ],
    }
    g["object_facts"].append(
        {
            "subject": "p",
            "object": "x",
            "predicate": "attends",
            "id": "in",
            "evidence": [],
        }
    )
    saved = deepcopy(g)
    key = ["player", "day"]
    new, changes = remap_direct(g, "doc", "Event", key)
    assert g == saved
    assert new["object_facts"][-1]["object"] == new["data_facts"][0]["subject"] == changes["entities"]["x"]
    assert remap_direct(new, "doc", "Event", key)[0] == new
    with pytest.raises(ValueError, match="collapse"):
        remap_direct(g, "doc", "Event", ["player"])
    with pytest.raises(ValueError, match="Missing"):
        remap_direct(g, "doc", "Event", ["player", "venue"])
    g["data_facts"].append(dict(g["data_facts"][0], value="another", id="extra"))
    with pytest.raises(ValueError, match="multivalued"):
        remap_direct(g, "doc", "Event", key)


def test_day_rejects_partial_or_ambiguous_dates():
    assert date_value("8 Mar 1873") == "1873-03-08"
    assert date_value("April 18 , 1991") == "1991-04-18"
    for value in ("1978–1981", "1983", "02/03/2020", "2021-02-29", "1 Mon 2010"):
        with pytest.raises(ValueError):
            date_value(value)
