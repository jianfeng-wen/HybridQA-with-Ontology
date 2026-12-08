from fibo_hybridqa.candidate.scoped_evidence import (
    build_scope_links,
    execute_scoped,
    retrieve_passages,
    verified_excerpt,
)
from fibo_hybridqa.data import adapt_context


def recast_example():
    raw = {"table": {"uid": "example", "table": [
        ["2019", "As Previously Reported", "Adjustments", "As Recast"],
        ["Operating Income", "130", "-10", "120"],
        ["2018", "As Previously Reported", "Adjustments", "As Recast"],
        ["Operating Income", "105", "-5", "100"],
    ]}, "paragraphs": [
        {"uid": "basis", "order": 1, "text": "The following reconciliations show the effect of the reclassification in 2019 and 2018."},
        {"uid": "definition", "order": 2, "text": "A reserve represents expected returns."},
    ], "questions": []}
    source, _, _ = adapt_context(raw, "train")
    cid = source["context_id"]
    dimensions = [
        {"id": "metric", "label": "Operating Income"},
        {"id": "recast", "label": "As Recast"},
        {"id": "reported", "label": "As Previously Reported"},
        {"id": "usd", "label": "USD", "unit_kind": "money"},
        {"id": "2019", "label": "2019"}, {"id": "2018", "label": "2018"},
    ]
    observations = [{
        "id": cell, "cell_id": cell, "source_id": f"{cid}:cell:{cell[1]}:{cell[3]}",
        "source_type": "table_cell", "raw_value": value, "normalized_value": value,
        "normalization_factor": "1", "evidence": [],
        "bindings": {"metric": ["metric"], "period": [year], "category": [basis], "unit": ["usd"]},
    } for cell, value, year, basis in (
        ("r1c3", "120", "2019", "recast"), ("r3c3", "100", "2018", "recast"),
        ("r3c1", "105", "2018", "reported"),
    )]
    return {"context_id": cid, "dimensions": dimensions, "observations": observations}, source


def test_first_find_note_then_select_same_basis_operands_only():
    graph, source = recast_example()
    links = build_scope_links(graph, source)
    link, = links
    opened = {link["binding_id"]}
    args = graph, source, links, opened, link["binding_id"], "difference"
    result = execute_scoped(*args, ["r1c3", "r3c3"], "What was the change from 2018 to 2019?")
    assert result["answer"]["value"] == "20"
    assert [e["location"] for e in result["citations"]] == ["p0", "r0c3", "r2c3", "r1c3", "r3c3"]
    for cells in (["r1c3", "r3c1"], ["r1c3", "r3c3"]):
        failure = execute_scoped(*args, cells, "Compare with 2018 as previously reported")["failure"]
        assert failure["code"] == "incompatible_reporting_basis"
    assert execute_scoped(graph, source, links, set(), link["binding_id"], "lookup", ["r1c3"], "")[
        "failure"]["code"] == "reporting_basis_not_observed"


def test_unlinked_definition_remains_retrievable_without_scope_authority():
    graph, source = recast_example()
    hits = retrieve_passages(source, build_scope_links(graph, source), "What does a reserve represent?", 2)
    definition = next(h for h in hits if h["location"] == "p1")
    assert definition["scope_links"] == []
    evidence = {definition["evidence_id"]: definition}
    assert verified_excerpt(evidence, definition["evidence_id"], "expected returns")["answer"]["value"] == "expected returns"
    assert verified_excerpt(evidence, definition["evidence_id"], "guaranteed returns")["answer"] is None
