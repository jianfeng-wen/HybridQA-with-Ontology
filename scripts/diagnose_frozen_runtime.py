"""Prepare a next-version Judge queue from immutable inference traces."""
from pathlib import Path

from evaluate_planner import jsonl
from fibo_hybridqa.sales_pilot import read, save

OUT = Path(__file__).resolve().parents[1]/"outputs/frozen_runtime"
REPAIR_TARGETS = {
    "unverified_membership":("construction","Find source-supported detail/total membership; retain refusal until verified."),
    "normalization_scale_unknown":("construction","Locate a source-supported monetary multiplier; retain only reported values until verified."),
    "function_period_mismatch":("planning","Inspect requested and resolved periods without overriding the function guard."),
    "no_matching_observation":("retrieval","Check graph coverage and the chosen selector."),
    "insufficient_text_evidence":("evidence","Check whether the source paragraph contains and links the requested fact."),
}


def main():
    report = read(OUT/"evaluation.json")
    items = []
    for row in jsonl(OUT/"traces.jsonl"):
        if not row["failure"] and row["accepted"]:
            continue
        assert row["release_id"] == report["release_id"]
        failure = row["failure"] or {}
        stage, suggestion = REPAIR_TARGETS.get(failure.get("code"),
            (failure.get("stage","evaluation"),"Replay the frozen trace and inspect the mismatched reference checks."))
        items.append({"case_id":row["case_id"],"failure":row["failure"],
                      "classification":"expected_refusal" if row["accepted"] else "unexpected_mismatch",
                      "target_stage":stage,"suggestion":suggestion,"selected_cells":row["selected_cells"]})
    save(OUT/"judge_queue.json",{"release_id":report["release_id"],"status":"next_version_review","items":items})


if __name__ == "__main__":
    main()

