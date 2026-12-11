"""Budgeted pairwise LLM verifier for entity-resolution unknown candidates."""
from copy import deepcopy
from pathlib import Path
from typing import Literal

from pydantic import Field

from . import sequential_schema_v4 as s


class PairwiseEntityDecision(s.Strict):
    decision: Literal["same", "different", "unknown"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=800)
    evidence_refs: list[str] = Field(default_factory=list, max_length=16)


class PairwiseLLMVerifier:
    def __init__(
        self,
        client,
        cache,
        prompt,
        min_confidence=0.85,
        max_output_tokens=None,
    ):
        if client is None:
            raise ValueError("Pairwise LLM verifier requires a model client")
        self.client = client
        self.cache = Path(cache) / "entity_pairs"
        self.prompt = prompt
        self.min_confidence = float(min_confidence)
        self.max_output_tokens = max_output_tokens
        self.receipts = []

    def _evidence_refs(self, context):
        refs = set()
        for side in ("left", "right"):
            for evidence in context[side].get("evidence", []):
                if evidence.get("source_id"):
                    refs.add(evidence["source_id"])
        for group in ("data_facts", "object_facts"):
            for fact in context.get(group, []):
                for evidence in fact.get("evidence", []):
                    if evidence.get("source_id"):
                        refs.add(evidence["source_id"])
        return refs

    def _validate(self, value, context):
        decision = PairwiseEntityDecision.model_validate(value).model_dump()
        refs = self._evidence_refs(context)
        invalid = sorted(set(decision["evidence_refs"]) - refs)
        if invalid:
            raise ValueError(
                "Unknown or invented evidence_refs: "
                + repr(invalid)
                + "; use only exact source_id values from the pair context"
            )
        if decision["decision"] in ("same", "different") and not decision["evidence_refs"]:
            raise ValueError(
                decision["decision"]
                + " decision requires at least one exact evidence_ref"
            )
        return decision

    def __call__(self, context):
        original_env = {}
        if self.max_output_tokens is not None:
            key = "LLM_MAX_TOKENS"
            original_env[key] = self.client.env.get(key)
            self.client.env[key] = str(self.max_output_tokens)
        try:
            value, key = s.invoke(
                self.client,
                self.prompt,
                {"pair": deepcopy(context)},
                PairwiseEntityDecision,
                lambda response: self._validate(response, context),
                self.cache,
            )
        finally:
            if self.max_output_tokens is not None:
                key_name = "LLM_MAX_TOKENS"
                previous = original_env[key_name]
                if previous is None:
                    self.client.env.pop(key_name, None)
                else:
                    self.client.env[key_name] = previous
        receipt = {
            "request_key": key,
            "left_id": context["left"]["id"],
            "right_id": context["right"]["id"],
            **value,
        }
        self.receipts.append(receipt)
        return {**value, "request_key": key}


def load_prompt(root):
    return (
        Path(root)
        / "prompts/function_pipeline_hybridqa_v7/entity_pair_verifier.md"
    ).read_text(encoding="utf-8")
