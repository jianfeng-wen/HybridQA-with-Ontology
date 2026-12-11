from copy import deepcopy

from fibo_hybridqa.source_chunk_v7 import chunk_coverage, plan_source_chunks


def source():
    cells = []
    for row in range(7):
        for column in range(3):
            cells.append({
                "id": "c:cell:" + str(row) + ":" + str(column),
                "row": row,
                "column": column,
                "raw_text": ("header" if row == 0 else "row-" + str(row)) + "-" + str(column),
                "links": ["wiki-row-" + str(row)] if row and column == 0 else [],
            })
    long_text = " ".join("Sentence " + str(i) + " has source content." for i in range(500))
    return {
        "context_id": "ctx",
        "split": "train",
        "table": {
            "uid": "table",
            "title": "Table title",
            "url": "https://example.test/table",
            "header_rows": [0],
            "row_lengths": [3] * 7,
            "cells": cells,
        },
        "paragraphs": [
            {"id": "c:metadata:title", "kind": "table_metadata", "order": 0, "text": "Table title"},
            {"id": "c:passage:p1", "kind": "linked_passage", "order": 1,
             "linked_cells": ["c:cell:1:0"], "text": "Short passage about row 1."},
            {"id": "c:passage:p2", "kind": "linked_passage", "order": 2,
             "linked_cells": ["c:cell:4:0"], "text": long_text},
        ],
    }


def test_chunk_plan_is_deterministic_and_covers_every_source_unit():
    value = source()
    first = plan_source_chunks(value, rows_per_chunk=2, max_chars=900,
                               passage_max_chars=700, overlap=80)
    second = plan_source_chunks(deepcopy(value), rows_per_chunk=2, max_chars=900,
                                passage_max_chars=700, overlap=80)
    assert first == second
    assert chunk_coverage(value, first)["complete"]
    assert len({chunk["chunk_id"] for chunk in first}) == len(first)
    assert any(chunk["kind"] == "table_rows" for chunk in first)
    assert any(chunk["kind"] == "passage" and chunk["window"] for chunk in first)


def test_active_chunk_carries_only_its_rows_and_linked_header_cells():
    chunks = plan_source_chunks(source(), rows_per_chunk=2, max_chars=900,
                                passage_max_chars=700, overlap=80)
    table = next(chunk for chunk in chunks if chunk["kind"] == "table_rows")
    rows = {cell["row"] for cell in table["source"]["table"]["cells"]}
    assert 0 in rows
    assert len(rows) <= 3
    passage = next(chunk for chunk in chunks
                   if chunk["kind"] == "passage" and chunk["window"])
    assert {"id", "text"} <= passage["source"]["paragraphs"][0].keys()
    assert "window" in passage["source"]["paragraphs"][0]
