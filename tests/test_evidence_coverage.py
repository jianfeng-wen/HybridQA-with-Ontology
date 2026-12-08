from fibo_hybridqa.evidence_coverage import table_dimension_evidence


def test_structural_coverage_excludes_unbound_candidates_and_unit_anchors():
    graph = {
        "observations": [
            {"id": "chosen", "bindings": {"period": ["p"], "unit": ["u"]}},
            {"id": "other", "bindings": {"metric": ["m"]}},
        ],
        "dimensions": [
            {"id": "p", "kind": "period", "evidence": [{"source": "r0c1", "quote": "2019"}]},
            {"id": "m", "kind": "metric", "evidence": [{"source": "r1c0", "quote": "Sales"}]},
            {"id": "u", "kind": "unit", "evidence": [{"source": "r1c1", "quote": "$ 50.5"}]},
            {"id": "extra", "kind": "metric", "evidence": [{"source": "r2c0", "quote": "Wrong quote"}]},
        ],
    }
    locations = {cell: {"text": text} for cell, text in {
        "r0c1": "FY 2019", "r1c0": "Sales", "r1c1": "$ 50.5", "r2c0": "Other",
    }.items()}
    assert table_dimension_evidence(graph, locations) == {"r0c1", "r1c0"}
    assert table_dimension_evidence(graph, locations, candidate_ids={"chosen"}) == {"r0c1"}
    assert table_dimension_evidence(graph, locations, candidate_ids=set()) == set()
