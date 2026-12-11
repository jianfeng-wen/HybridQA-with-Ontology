from fibo_hybridqa.graph_merge_v7 import (
    materialize_primary_key_labels,
    materialize_unique_country_from_evidence,
    merge_chunk_graphs,
)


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


def test_merge_unifies_same_label_and_wiki_uri_across_table_and_passage():
    source = {
        "context_id": "ctx",
        "table": {
            "cells": [
                {
                    "id": "cell",
                    "raw_text": "Horace James",
                    "links": ["/wiki/Horace_James"],
                }
            ]
        },
        "paragraphs": [
            {
                "id": "passage",
                "kind": "linked_passage",
                "source_uid": "/wiki/Horace_James",
                "text": "Horace James is Jamaican.",
            }
        ],
    }
    table = {
        "entities": [
            {
                "id": "table_player",
                "class_id": "Player",
                "label": "Horace James",
                "evidence": [{"source_id": "cell", "quote": "Horace James"}],
            },
            {
                "id": "row",
                "class_id": "LeagueSeasonRow",
                "label": "2012",
                "evidence": [{"source_id": "cell", "quote": "Horace James"}],
            },
        ],
        "object_facts": [
            {
                "id": "scorer",
                "subject": "row",
                "predicate": "row_best_scorer",
                "object": "table_player",
                "evidence": [{"source_id": "cell", "quote": "Horace James"}],
            }
        ],
        "data_facts": [],
        "issues": [],
    }
    passage = {
        "entities": [
            {
                "id": "passage_player",
                "class_id": "Player",
                "label": "Horace James",
                "evidence": [{"source_id": "passage", "quote": "Horace James"}],
            }
        ],
        "object_facts": [],
        "data_facts": [
            {
                "id": "nationality",
                "subject": "passage_player",
                "predicate": "player_nationality_label",
                "value": "Jamaican",
                "evidence": [{"source_id": "passage", "quote": "Jamaican"}],
            }
        ],
        "issues": [],
    }
    graph, ledger = merge_chunk_graphs(
        [table, passage], ["table", "passage"], source=source
    )
    players = [
        entity for entity in graph["entities"] if entity["class_id"] == "Player"
    ]
    assert len(players) == 1
    retained = players[0]["id"]
    assert graph["object_facts"][0]["object"] == retained
    assert graph["data_facts"][0]["subject"] == retained
    assert ledger["entity_aliases"]


def test_materialize_primary_key_from_source_backed_entity_label():
    source = {"context_id": "ctx", "table": {"cells": []}, "paragraphs": []}
    schema = {
        "classes": [
            {
                "id": "FootballClub",
                "primary_key": [["club_name"]],
                "parents": [],
            }
        ],
        "data_properties": [
            {"id": "club_name", "datatype": "string"},
        ],
    }
    graph = {
        "entities": [
            {
                "id": "club",
                "class_id": "FootballClub",
                "label": "Amal Atbara",
                "evidence": [{"source_id": "cell", "quote": "Amal Atbara"}],
                "chunk_ids": ["table"],
            }
        ],
        "object_facts": [],
        "data_facts": [],
    }
    ledger = {"data_fact_chunks": {}}
    ledger = materialize_primary_key_labels(graph, schema, source, ledger)
    fact = graph["data_facts"][0]
    assert fact["value"] == "Amal Atbara"
    assert fact["predicate"] == "club_name"
    assert ledger["data_fact_chunks"][fact["id"]] == ["table"]


def test_materialize_unique_country_only_from_supporting_evidence():
    source = {"context_id": "ctx", "table": {"cells": []}, "paragraphs": []}
    schema = {
        "classes": [
            {"id": "FootballClub", "primary_key": [], "parents": []},
        ],
        "data_properties": [
            {
                "id": "club_country",
                "datatype": "string",
                "semantic_role": "club_country",
                "domain": "FootballClub",
            }
        ],
    }
    graph = {
        "entities": [
            {
                "id": "tulsa",
                "class_id": "FootballClub",
                "label": "Tulsa Roughnecks",
                "evidence": [
                    {
                        "source_id": "passage",
                        "quote": "playing in the United States",
                    }
                ],
                "chunk_ids": ["passage"],
            }
        ],
        "object_facts": [],
        "data_facts": [],
    }
    ledger = {"data_fact_chunks": {}}
    ledger = materialize_unique_country_from_evidence(
        graph, schema, source, ledger
    )
    fact = graph["data_facts"][0]
    assert fact["predicate"] == "club_country"
    assert fact["value"] == "United States"
    assert ledger["data_fact_chunks"][fact["id"]] == ["passage"]


def test_country_materialization_does_not_match_words_or_entity_label():
    from fibo_hybridqa.graph_merge_v7 import _country_matches

    assert _country_matches("these clubs are based in the league") == []
    source = {"context_id": "ctx", "table": {"cells": []}, "paragraphs": []}
    schema = {
        "classes": [
            {"id": "FootballClub", "primary_key": [], "parents": []},
        ],
        "data_properties": [
            {
                "id": "club_country",
                "datatype": "string",
                "semantic_role": "club_country",
                "domain": "FootballClub",
            }
        ],
    }
    graph = {
        "entities": [
            {
                "id": "club",
                "class_id": "FootballClub",
                "label": "Pos Malaysia",
                "evidence": [{"source_id": "cell", "quote": "Pos Malaysia"}],
                "chunk_ids": ["table"],
            }
        ],
        "object_facts": [],
        "data_facts": [],
    }
    materialize_unique_country_from_evidence(
        graph, schema, {**source, "table": {"cells": [{"id": "cell", "raw_text": "Pos Malaysia"}]}}, {"data_fact_chunks": {}}
    )
    assert graph["data_facts"] == []
