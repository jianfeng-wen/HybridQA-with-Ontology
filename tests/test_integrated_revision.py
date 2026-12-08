import json

import pytest

from fibo_hybridqa.candidate.runtime import CandidateRuntime
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.schema_workflow import digest, schema_draft
from fibo_hybridqa.semantic_linking import payload


def record():
    source, _, _ = adapt_context({"table": {"uid": "integration", "table": [
        ["USDm", "Years Ended December 31,", ""],
        ["", "2019", "2018"],
        ["Revenue:", "", ""],
        ["Subscriptions", "6", "7"],
        ["Services", "2", "3"],
        ["Total revenue", "8", "10"],
    ]}, "paragraphs": [], "questions": []}, "dev")
    source = payload(source)

    def dim(key, kind, label, loc, *, unit=None, scale=None):
        return {"id": key, "kind": kind, "label": label, "unit_kind": unit, "scale": scale,
                "evidence": [{"source": loc, "quote": label}]}

    categories = ("Subscriptions", "Services", "Total revenue")
    dimensions = [dim("revenue", "metric", "Revenue", "r2c0"),
                  dim("usd", "unit", "USDm", "r0c0", unit="money", scale=1000000),
                  dim("2019", "period", "2019", "r1c1"), dim("2018", "period", "2018", "r1c2")]
    cells = [{"cell_id": f"r1c{col}", "classification": "header", "dimension_ids": [], "reason": "year"}
             for col in (1, 2)]
    for r, category in enumerate(categories, 3):
        dimensions.append(dim(f"cat{r}", "category", category, f"r{r}c0"))
        cells.extend({"cell_id": f"r{r}c{col}", "classification": "observation",
                      "dimension_ids": ["revenue", "usd", year, f"cat{r}"], "reason": "amount"}
                     for col, year in enumerate(("2019", "2018"), 1))
    return {"source": source, "context_id": source["context_id"], "source_sha256": digest(source),
            "interpretation": {"dimensions": dimensions, "cells": cells, "text_links": []}}


@pytest.mark.parametrize(("question", "operation", "categories", "years", "expected"), [
    ("What was the total revenue for 2018 and 2019 combined?", "sum",
     ("Total revenue", "Total revenue"), ("2018", "2019"), "18000000"),
    ("What share of total revenue came from subscriptions in 2019?", "share",
     ("Subscriptions", "Total revenue"), ("2019", "2019"), "0.75"),
])
def test_integrated_build_turns_scaled_values_into_executable_plans(question, operation, categories, years, expected):
    runtime = CandidateRuntime.__new__(CandidateRuntime)
    runtime.schema = schema_draft([], [], "https://example.org/test/")
    runtime.fibo_index = {}
    runtime.manifest = {"top_k": 8}
    runtime.release_id = "test"
    if operation == "share":
        from fibo_hybridqa.function_library import SAFE_STEPS

        runtime.definition = {"name": "category_share_same_period", "description": "Test share definition",
                              "inputs": "member_selectors_and_whole_selector", "output": "ratio_with_source_evidence",
                              "steps": SAFE_STEPS}

    class Planner:
        def complete(self, prompt, packet):
            assert packet["catalog"]["partitions"]
            return json.dumps({"status": "planned", "reason": "test plan",
                               "query": {"operation": operation, "selectors": [
                                   {"metric": "Revenue", "category": category, "period": year}
                                   for category, year in zip(categories, years, strict=True)]}}), {}, "stop"

    result = runtime.answer_record(record(), question, Planner())
    assert result["construction"]["baseline_observations"] == 0
    assert result["construction"]["candidate_observations"] == 6
    assert len(result["construction"]["added_partitions"]) == 2
    assert result["execution"]["answer"]["value"] == expected

