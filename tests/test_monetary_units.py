import pytest

from fibo_hybridqa.candidate.monetary_units import observation_views, prove_unit
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.schema_workflow import digest, schema_draft
from fibo_hybridqa.semantic_linking import payload


@pytest.mark.parametrize(("anchor", "scale", "currency"), [
    ("Group profit (£m)", 1000000, "GBP"),
    ("Group profit ($M)", 1000000, None),
    ("Group profit (USDm)", 1000000, "USD"),
    ("Group profit (CADk)", 1000, "CAD"),
])
def test_recovers_same_row_unit_and_preserves_signed_value(anchor, scale, currency):
    source, _, _ = adapt_context({"table": {"uid": "compact", "table": [
        ["", "2019"], [anchor, "(1,250)"],
    ]}, "paragraphs": [], "questions": []}, "dev")

    def dimension(id_, kind, label, location, quote, unit_kind=None, factor=None):
        return {"id": id_, "kind": kind, "label": label, "unit_kind": unit_kind, "scale": factor,
                "evidence": [{"source": location, "quote": quote}]}

    record = {"context_id": source["context_id"], "source": source, "source_sha256": digest(payload(source)),
              "interpretation": {"dimensions": [
                  dimension("m", "metric", "Group profit", "r1c0", "Group profit"),
                  dimension("p", "period", "2019", "r0c1", "2019"),
                  dimension("u", "unit", "compact money unit", "r1c0", anchor, "money", scale)],
                  "cells": [{"cell_id": "r0c1", "classification": "header", "dimension_ids": [], "reason": "year"},
                            {"cell_id": "r1c1", "classification": "observation",
                             "dimension_ids": ["m", "p", "u"], "reason": "amount"}], "text_links": []}}
    original, candidate, events = observation_views(record, schema_draft([], [], "https://example.org/test/"))
    assert not original["observations"]
    row, = candidate["observations"]
    assert row["normalized_value"] == str(-1250 * scale)
    assert row["reported_number"] == "-1250"
    assert row["currency"] == currency
    assert events[0]["anchors"][0]["quote"] == anchor


@pytest.mark.parametrize(("anchor", "coordinate", "scale", "extra", "reason"), [
    ("Revenue per $M", "r3c0", 1000000, {}, "rate_or_per_unit_header"),
    ("£m", "r2c2", 1000000, {}, "no_local_compact_unit"),
    ("£m", "r3c0", 1000, {}, "conflicting_multiplier"),
    ("£m and USDm", "r3c0", 1000000, {}, "conflicting_currency"),
    ("£m", "r3c0", 1000000, {"r2c1": {"text": "£k"}}, "conflicting_multiplier"),
])
def test_compact_units_fail_closed(anchor, coordinate, scale, extra, reason):
    unit = {"unit_kind": "money", "scale": scale, "evidence": [{"source": coordinate, "quote": anchor}]}
    assert prove_unit("r3c1", unit, {coordinate: {"text": anchor}, **extra}) == (None, reason)

