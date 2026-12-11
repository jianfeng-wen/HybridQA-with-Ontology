from fibo_hybridqa.chunk_audit_v7 import audit_chunked_graph


def source():
    return {
        "context_id": "ctx",
        "table": {
            "header_rows": [0],
            "cells": [
                {"id": "h", "row": 0, "column": 0, "raw_text": "Name"},
                {"id": "a", "row": 1, "column": 0, "raw_text": "Alpha"},
                {"id": "b", "row": 2, "column": 0, "raw_text": "Beta"},
            ],
        },
        "paragraphs": [
            {"id": "p", "kind": "linked_passage", "text": "Alpha is linked."}
        ],
    }


def graph(evidence_id, issues=None):
    return {
        "entities": [
            {
                "id": "alpha",
                "class_id": "Thing",
                "label": "Alpha",
                "evidence": [{"source_id": evidence_id, "quote": "Alpha"}],
                "chunk_ids": ["chunk"],
            }
        ],
        "object_facts": [],
        "data_facts": [],
        "issues": issues or [],
        "quarantined": [],
    }


def chunk():
    src = source()
    src["paragraphs"] = []
    return {
        "chunk_id": "chunk",
        "source": src,
        "source_ids": ["h", "a", "b"],
    }


def test_chunk_audit_reports_unmapped_row_and_accepts_explicit_issue_only():
    merged = graph("a", ["Beta is not a factual record"])
    merged["issues"].append(
        "Merge conflict in data_facts missing from chunk chunk"
    )
    ledger = {
        "chunk_ids": ["chunk"],
        "entity_chunks": {"alpha": ["chunk"]},
        "object_fact_chunks": {},
        "data_fact_chunks": {},
        "conflicts": [
            {
                "kind": "data_facts",
                "item_id": "missing",
                "chunk_id": "chunk",
                "retained": {},
                "rejected": {},
            }
        ],
    }
    report = audit_chunked_graph(
        source(), [chunk()], [merged], merged, ledger, ["request"]
    )
    assert [row["status"] for row in report["rows"]] == ["entity", "issue_only"]
    assert report["coverage_complete"] is True
    assert report["merge"]["status"] == "passed"
    assert report["status"] == "passed"

    unissued = graph("a")
    unissued["issues"] = [
        "Merge conflict in data_facts missing from chunk chunk"
    ]
    report = audit_chunked_graph(
        source(), [chunk()], [unissued], unissued, ledger, ["request"]
    )
    assert [row["status"] for row in report["rows"]] == ["entity", "unmapped"]


def test_chunk_audit_rejects_evidence_from_another_chunk():
    merged = graph("outside")
    ledger = {
        "chunk_ids": ["chunk"],
        "entity_chunks": {"alpha": ["chunk"]},
        "object_fact_chunks": {},
        "data_fact_chunks": {},
        "conflicts": [],
    }
    report = audit_chunked_graph(
        source(), [chunk()], [merged], merged, ledger, ["request"]
    )
    assert report["hard_failures"] == ["chunk_evidence_outside_source_boundary"]
    assert report["evidence_boundary_violations"][0]["source_ids"] == ["outside"]
