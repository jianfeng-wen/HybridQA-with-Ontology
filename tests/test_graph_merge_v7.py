from fibo_hybridqa.graph_merge_v7 import merge_chunk_graphs


def test_chunk_merge_deduplicates_and_retains_chunk_provenance():
    first = {
        "entities": [{"id": "E1", "class_id": "A", "label": "x",
                      "evidence": [{"source_id": "s1", "quote": "x"}]}],
        "object_facts": [],
        "data_facts": [{"id": "D1", "subject": "E1", "predicate": "name", "value": "x",
                        "evidence": [{"source_id": "s1", "quote": "x"}], "unit": None}],
        "issues": ["first issue"],
        "quarantined": [],
        "unit_resolution_issues": [],
        "identity_normalization": {},
    }
    second = {
        "entities": [{"id": "E1", "class_id": "A", "label": "x",
                      "evidence": [{"source_id": "s2", "quote": "x"}]}],
        "object_facts": [],
        "data_facts": [{"id": "D1", "subject": "E1", "predicate": "name", "value": "x",
                        "evidence": [{"source_id": "s2", "quote": "x"}], "unit": None}],
        "issues": ["second issue"],
        "quarantined": [],
        "unit_resolution_issues": [],
        "identity_normalization": {},
    }
    graph, ledger = merge_chunk_graphs([first, second], ["k1", "k2"])
    assert graph["entities"][0]["chunk_ids"] == ["k1", "k2"]
    assert len(graph["entities"][0]["evidence"]) == 2
    assert graph["data_facts"][0]["chunk_ids"] == ["k1", "k2"]
    assert ledger["entity_chunks"] == {"E1": ["k1", "k2"]}
    assert set(graph["issues"]) == {"first issue", "second issue"}


def test_chunk_merge_records_conflicting_fact_payloads():
    base = {
        "entities": [], "object_facts": [], "issues": [],
        "quarantined": [], "unit_resolution_issues": [], "identity_normalization": {},
    }
    first = {**base, "data_facts": [{"id": "D1", "subject": "E", "predicate": "p",
                                     "value": "1", "evidence": [], "unit": None}]}
    second = {**base, "data_facts": [{"id": "D1", "subject": "E", "predicate": "p",
                                      "value": "2", "evidence": [], "unit": None}]}
    graph, ledger = merge_chunk_graphs([first, second], ["k1", "k2"])
    assert len(ledger["conflicts"]) == 1
    assert graph["data_facts"][0]["value"] == "1"
    assert any("Merge conflict" in issue for issue in graph["issues"])
