from fibo_hybridqa.entity_resolution_v7 import (
    _entity_uris,
    resolve_entities,
    source_uri_map,
)


def source():
    return {
        "table": {
            "cells": [
                {
                    "id": "cell",
                    "raw_text": "Example",
                    "links": ["/wiki/Example"],
                }
            ]
        },
        "paragraphs": [
            {
                "id": "passage",
                "source_uid": "/wiki/Example",
                "kind": "linked_passage",
                "text": "Example passage.",
            }
        ],
    }


def entity(entity_id, label, source_id, class_id="Club"):
    return {
        "id": entity_id,
        "class_id": class_id,
        "label": label,
        "evidence": [{"source_id": source_id, "quote": label}],
    }


def schema(primary_key=None):
    return {
        "classes": [
            {
                "id": "Club",
                "label": "Club",
                "parents": [],
                "primary_key": primary_key or [],
            }
        ],
        "data_properties": [
            {"id": "club_name", "datatype": "string"},
            {"id": "country", "datatype": "string"},
        ],
    }


def facts(entity_id):
    return [
        {
            "id": "name:" + entity_id,
            "subject": entity_id,
            "predicate": "club_name",
            "value": "Example",
        }
    ]


def test_same_wiki_uri_merges_label_variants():
    report = resolve_entities(
        [
            entity("a", "Example FC", "cell"),
            entity("b", "Example", "passage"),
        ],
        [],
        [],
        source(),
        schema(),
    )
    assert report["clusters"] == [["a", "b"]]
    assert report["accepted_pairs"][0]["features"]["same_uri"]


def test_shared_cell_links_are_assigned_to_matching_entity_labels_only():
    source_value = {
        "table": {
            "cells": [
                {
                    "id": "shared",
                    "raw_text": "Alpha Beta",
                    "links": ["/wiki/Alpha", "/wiki/Beta"],
                }
            ]
        },
        "paragraphs": [],
    }
    uri_map = source_uri_map(source_value)
    alpha = entity("a", "Alpha", "shared")
    beta = entity("b", "Beta", "shared")
    assert _entity_uris(alpha, uri_map) == {"/wiki/Alpha"}
    assert _entity_uris(beta, uri_map) == {"/wiki/Beta"}


def test_article_uri_is_not_inherited_by_other_entities_mentioned_inside():
    source_value = {
        "table": {"cells": []},
        "paragraphs": [
            {
                "id": "article",
                "source_uid": "/wiki/Some_Club",
                "kind": "linked_passage",
                "text": "Some Club signed Player One.",
            }
        ],
    }
    uri_map = source_uri_map(source_value)
    player = entity("player", "Player One", "article")
    assert _entity_uris(player, uri_map) == set()


def test_same_primary_key_merges_even_when_labels_differ():
    report = resolve_entities(
        [
            entity("a", "Al-Amal", "cell"),
            entity("b", "Amal Atbara", "passage"),
        ],
        [
            {"id": "ka", "subject": "a", "predicate": "club_name", "value": "Amal Atbara"},
            {"id": "kb", "subject": "b", "predicate": "club_name", "value": "Amal Atbara"},
        ],
        [],
        {"table": {"cells": []}, "paragraphs": []},
        schema([["club_name"]]),
    )
    assert report["clusters"] == [["a", "b"]]
    assert report["accepted_pairs"][0]["features"]["same_primary_key"]


def test_same_label_different_uri_is_rejected_without_shared_key():
    source_value = source()
    source_value["paragraphs"][0]["source_uid"] = "/wiki/Example_(other)"
    report = resolve_entities(
        [
            entity("a", "Example", "cell"),
            entity("b", "Example", "passage"),
        ],
        [],
        [],
        source_value,
        schema(),
    )
    assert report["clusters"] == []
    assert report["rejected_candidates"][0]["features"]["conflicting_uri"]


def test_similar_label_without_strong_identifier_is_candidate_only():
    report = resolve_entities(
        [
            entity("a", "Mohamed Salah", "x"),
            entity("b", "Mohamed Salah Hamed", "y"),
        ],
        [],
        [],
        {"table": {"cells": [{"id": "x"}, {"id": "y"}]}, "paragraphs": []},
        schema(),
    )
    assert report["clusters"] == []
    assert report["ambiguous_candidates"]
    assert report["policy"]["lexical_similarity_alone_merges"] is False


def test_conflicting_source_backed_country_blocks_uri_merge():
    report = resolve_entities(
        [
            entity("a", "Example FC", "cell"),
            entity("b", "Example", "passage"),
        ],
        [
            {"id": "ca", "subject": "a", "predicate": "club_country", "value": "A"},
            {"id": "cb", "subject": "b", "predicate": "club_country", "value": "B"},
        ],
        [],
        source(),
        schema(),
    )
    assert report["clusters"] == []
    assert report["rejected_candidates"][0]["reason"].startswith("conflicting")


def test_optional_pair_verifier_can_promote_ambiguous_similarity():
    report = resolve_entities(
        [
            entity("a", "Mohamed Salah", "x"),
            entity("b", "Mohamed Salah Hamed", "y"),
        ],
        [],
        [],
        {"table": {"cells": [{"id": "x"}, {"id": "y"}]}, "paragraphs": []},
        schema(),
        verifier=lambda pair: {
            "decision": "same",
            "confidence": 0.9,
            "reason": "context verifier confirms the alias",
            "evidence_refs": ["x", "y"],
        },
    )
    assert report["clusters"] == [["a", "b"]]
    assert report["accepted_pairs"][0]["reason"] == "context verifier confirms the alias"
