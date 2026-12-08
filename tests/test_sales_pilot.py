from decimal import Decimal
import json
from pathlib import Path

import pytest
from rdflib import Graph
from rdflib.compare import isomorphic
from fibo_hybridqa.sales_pilot import parse_number, finalize, run, verify_queries

ROOT = Path(__file__).resolve().parents[1]


def test_numeric_parser_keeps_scale_explicit():
    assert parse_number("$ 71,822") == Decimal("71822")
    assert parse_number("12%") == Decimal("12")
    for invalid in ("-", "1,23", "12abc", ""):
        with pytest.raises(ValueError):
            parse_number(invalid)


def test_patches_reject_drift_and_preserve_original():
    original = {"items":[{"concept_id":"a", "status":"reference", "iri":"x"}]}
    patch = {"concept_id":"a", "before":{"iri":"x"}, "after":{"iri":None,"status":"uncertain"}, "reason":"scope"}
    assert not finalize(original, [patch])["items"][0]["reference_usable"]
    assert original["items"][0]["iri"] == "x"
    patch["before"]["iri"] = "changed"
    with pytest.raises(ValueError):
        finalize(original, [patch])


def test_pilot_from_normal_entry(tmp_path):
    pilot = ROOT / "outputs/schema_hybrid_pilot"
    review = ROOT / "outputs/scoped_review/scoped_review.json"
    if not review.exists():
        pytest.skip("Local financial source pilot required")
    output = tmp_path / "build"
    summary = run(ROOT / "configs/sales_pilot.json", pilot, review, output)
    assert summary["observations"] == 28
    graph = Graph().parse(output / "graph.ttl")
    assert isomorphic(graph, Graph().parse(output / "graph.owl"))
    observations = json.loads((output / "observations.json").read_text(encoding="utf-8"))
    assert len({o["id"] for o in observations}) == 28
    for obs in observations:
        assert Decimal(obs["reported_number"]) * Decimal(obs["normalization_factor"]) == Decimal(obs["normalized_value"])
        assert obs["currency"] is None
    with pytest.raises(FileExistsError):
        run(ROOT / "configs/sales_pilot.json", pilot, review, output)

