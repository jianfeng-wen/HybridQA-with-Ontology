from types import SimpleNamespace

import pytest

from fibo_hybridqa import entity_pair_verifier_v7 as verifier_module
from fibo_hybridqa.entity_pair_verifier_v7 import PairwiseLLMVerifier
from fibo_hybridqa.entity_resolution_v7 import resolve_entities


def context():
    return {
        "class_id": "Player",
        "left": {
            "id": "left",
            "label": "David McCreery",
            "aliases": ["david mccreery"],
            "wiki_uris": ["/wiki/David_McCreery"],
            "primary_key": None,
            "evidence": [
                {"source_id": "source:a", "quote": "David McCreery was born in 1957"}
            ],
        },
        "right": {
            "id": "right",
            "label": "David McCreery",
            "aliases": ["david mccreery"],
            "wiki_uris": ["/wiki/David_McCreery"],
            "primary_key": None,
            "evidence": [
                {"source_id": "source:b", "quote": "David McCreery played for Tulsa"}
            ],
        },
        "features": {"same_uri": True, "conflicting_uri": False},
        "data_facts": [],
        "object_facts": [],
        "neighbor_labels": {},
    }


def test_pairwise_verifier_sends_only_pair_context_and_restores_token_budget(
    monkeypatch, tmp_path
):
    seen = []
    client = SimpleNamespace(env={"LLM_MAX_TOKENS": "65536"})

    def invoke(client_value, prompt, payload, model, validator, cache):
        seen.append((prompt, payload, client_value.env["LLM_MAX_TOKENS"]))
        value = {
            "decision": "same",
            "confidence": 0.94,
            "reason": "Same source identity and career context.",
            "evidence_refs": ["source:a", "source:b"],
        }
        return validator(value), "pair-key"

    monkeypatch.setattr(verifier_module.s, "invoke", invoke)
    verifier = PairwiseLLMVerifier(
        client,
        tmp_path,
        "pair prompt",
        min_confidence=0.85,
        max_output_tokens=1200,
    )
    result = verifier(context())
    assert result["decision"] == "same"
    assert result["request_key"] == "pair-key"
    assert seen[0][1] == {"pair": context()}
    assert "question" not in seen[0][1] and "gold" not in seen[0][1]
    assert seen[0][2] == "1200"
    assert client.env["LLM_MAX_TOKENS"] == "65536"
    assert verifier.receipts[0]["request_key"] == "pair-key"


def test_pairwise_verifier_rejects_invented_evidence_reference(tmp_path):
    client = SimpleNamespace(env={})
    verifier = PairwiseLLMVerifier(client, tmp_path, "pair prompt")
    with pytest.raises(ValueError, match="invented evidence_refs"):
        verifier._validate(
            {
                "decision": "same",
                "confidence": 0.9,
                "reason": "Invented citation.",
                "evidence_refs": ["source:invented"],
            },
            context(),
        )


def test_resolver_only_sends_unknown_pairs_to_pairwise_verifier():
    calls = []

    class Verifier:
        min_confidence = 0.8

        def __call__(self, pair):
            calls.append(pair)
            return {
                "decision": "different",
                "confidence": 0.95,
                "reason": "Different birth dates.",
                "evidence_refs": [
                    pair["left"]["evidence"][0]["source_id"],
                    pair["right"]["evidence"][0]["source_id"],
                ],
            }

    def entity(entity_id, label, evidence_id, quote):
        return {
            "id": entity_id,
            "class_id": "Player",
            "label": label,
            "evidence": [{"source_id": evidence_id, "quote": quote}],
        }

    report = resolve_entities(
        [
            entity("left", "David McCreery", "a", "born in 1957"),
            entity("right", "David McCreery", "b", "born in 1971"),
        ],
        [],
        [],
        {
            "table": {"cells": [{"id": "a"}, {"id": "b"}]},
            "paragraphs": [],
        },
        {"classes": [], "data_properties": []},
        verifier=Verifier(),
    )
    assert len(calls) == 1
    assert report["clusters"] == []
    assert report["rejected_candidates"][0]["verification_status"] == "verified_different"


def test_rule_resolved_pairs_do_not_call_pairwise_verifier():
    calls = []

    class Verifier:
        min_confidence = 0.8

        def __call__(self, pair):
            calls.append(pair)
            return {
                "decision": "different",
                "confidence": 1,
                "reason": "should not be called",
                "evidence_refs": [],
            }

    report = resolve_entities(
        [
            {
                "id": "a",
                "class_id": "Club",
                "label": "A FC",
                "evidence": [{"source_id": "a", "quote": "A FC"}],
            },
            {
                "id": "b",
                "class_id": "Club",
                "label": "A",
                "evidence": [{"source_id": "b", "quote": "A"}],
            },
        ],
        [],
        [],
        {
            "table": {
                "cells": [
                    {"id": "a", "links": ["/wiki/A"]},
                    {"id": "b", "links": ["/wiki/A"]},
                ]
            },
            "paragraphs": [],
        },
        {"classes": [], "data_properties": []},
        verifier=Verifier(),
    )
    assert calls == []
    assert report["clusters"] == [["a", "b"]]
    assert report["accepted_pairs"][0]["reason"] == "same class and exact wiki URI"
