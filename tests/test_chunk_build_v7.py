from fibo_hybridqa import chunk_build_v7
from fibo_hybridqa import source_units_hybridqa_v6 as build


class Client:
    env = {
        "BUILD_MODE": "chunked",
        "BUILD_CHUNK_ROWS": "1",
        "BUILD_CHUNK_MAX_CHARS": "1000",
        "BUILD_PASSAGE_MAX_CHARS": "700",
        "BUILD_CHUNK_OVERLAP": "80",
    }


def source():
    cells = []
    for row in range(4):
        for column in range(2):
            cells.append({
                "id": "c:cell:" + str(row) + ":" + str(column),
                "row": row,
                "column": column,
                "raw_text": "Header"+str(column) if row == 0 else "r"+str(row)+"c"+str(column),
                "links": [],
            })
    return {
        "context_id": "ctx",
        "split": "train",
        "table": {
            "uid": "t",
            "title": "T",
            "url": "https://example.test/t",
            "header_rows": [0],
            "row_lengths": [2, 2, 2, 2],
            "cells": cells,
        },
        "paragraphs": [
            {"id": "c:metadata:title", "kind": "table_metadata", "order": 0, "text": "T"},
            {"id": "c:passage:p", "kind": "linked_passage", "order": 1,
             "linked_cells": ["c:cell:1:0"], "text": "Linked source passage."},
        ],
    }


def test_chunked_build_sends_one_graph_request_per_chunk(monkeypatch):
    seen = []
    def invoke(client, prompt, payload, model, validator, cache):
        if model.__name__ == "SourceUnits":
            return validator({"units": [], "bindings": [], "issues": []}), "units"
        seen.append(payload)
        return validator({"entities": [], "object_facts": [], "data_facts": [],
                          "issues": []}), "chunk-"+str(len(seen))
    monkeypatch.setattr(chunk_build_v7.s, "invoke", invoke)
    graph, key, units = chunk_build_v7.build_chunked_graph(
        Client(), "prompt", source(), {"classes": [], "object_properties": [],
                                        "data_properties": [], "constraints": []}, "cache"
    )
    assert len(seen) >= 2
    assert graph["chunking"]["coverage"]["complete"]
    assert len(graph["build_request_keys"]) == len(seen)
    assert units["build_mode"] == "chunked_v7"
    assert all("chunk_metadata" in payload for payload in seen)
    assert all("question" not in payload and "gold" not in payload for payload in seen)


def test_build_mode_dispatch_preserves_single_as_default(monkeypatch):
    calls = []
    monkeypatch.setattr(build, "build_units", lambda *args: ({}, "u"))
    monkeypatch.setattr(build, "build_graph_single", lambda *args: (calls.append("single") or {}, "k", {}))
    client = type("C", (), {"env": {}})()
    build.build_graph(client, "p", source(), {}, "cache")
    assert calls == ["single"]
