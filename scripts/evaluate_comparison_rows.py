"""Audit two-period row selection against original cells and live execution."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.row_runtime import RowRuntime
from prepare_comparison_rows import OUT, UIDS
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, digest, paths, read, save, sha, write_jsonl
from prepare_modular_evaluation import OUT as MODULAR
from run_formal_evaluation import read_lines
from score_formal_evaluation import match

KNOWN = "test_gold:879421d5f847fa3f6f3d92169c6b61ec"
KNOWN_CASES = [
    ("original_difference", "What was the change in deferred value in 2019 from 2018?", [], None),
    ("original_growth", "What was the percentage change in deferred value in 2019 from 2018?", [], None),
    ("clarified_difference", "What was the change in deferred revenue in 2019 from 2018?", ["r3c1", "r3c2"], "900000"),
    ("clarified_growth", "What was the percentage change in deferred revenue in 2019 from 2018?", ["r3c1", "r3c2"], "0.0225"),
    ("total_asset_control", "What was the change in total deferred income tax assets in 2019 from 2018?",
     ["r9c1", "r9c2"], "-5700000"),
]
EXPECTED_ROWS = {
    "b2786c1a-37de-4120-b03c-32bf5c81f157": 15, "fe11f001-3bfe-4089-8108-412676f0a780": 15,
    "61c265a7-bfcd-4b54-b83c-65881267a2c8": 2, "4c42c33e-d8b3-4b54-bb22-76c5600fbc09": 5,
    "93c3d11c-cf30-4464-a882-479f5f0b3f79": 11, "e3041bef-c305-431f-b165-54cb8bca77fb": 2,
    "8c13eea0-3bc9-44d4-9352-e8380333a791": 5, "95d916dc-67ce-4af0-8a84-574dce094c84": 22,
}


def cells(trace):
    return sorted(o["cell_id"] for o in (trace.get("execution") or {}).get("operands", []))


def main():
    env = dotenv_values(ENV)
    runtime = RowRuntime(RELEASE, env)
    path = MODULAR / "interpretation" / digest(KNOWN)[:16] / "interpretation.json"
    files = {KNOWN: path}
    failures = {}
    for row in read(OUT / "interpretation/summary.json")["results"]:
        if row["status"] == "success":
            files[row["context_id"]] = OUT / "interpretation" / row["file"]
        else:
            failures[row["context_id"]] = row
    graphs = {}
    for cid, filename in files.items():
        record = read(filename)
        _, graph, _ = runtime.build_views(record)
        graphs[cid] = (record["source"], graph)
    save(OUT / "source_smoke.json", graphs[KNOWN][0])
    cases = [{"case_id": key, "context_id": KNOWN, "question": question, "expected_cells": expected,
              "expected_numeric": value, "cohort": "diagnostic"} for key, question, expected, value in KNOWN_CASES]
    for record in read(paths()[0]):
        if record["table"]["uid"] not in UIDS:
            continue
        for q in record["questions"]:
            if q["uid"] in EXPECTED_ROWS:
                r = EXPECTED_ROWS[q["uid"]]
                cases.append({"case_id": q["uid"], "context_id": "dev:" + record["table"]["uid"], "question": q["question"],
                              "expected_cells": [f"r{r}c1", f"r{r}c2"], "cohort": "development",
                              "reference": {k: q[k] for k in ("answer", "answer_type", "scale", "derivation")}})

    if len(cases) != len(KNOWN_CASES) + len(EXPECTED_ROWS):
        raise ValueError("Missing replay cases")
    client = ModelClient(env)

    def solve(case):
        cid, q = case["context_id"], case["question"]
        if cid not in graphs:
            return {**case, "status": "construction_unavailable"}
        source, graph = graphs[cid]
        old = super(RowRuntime, runtime).answer_candidate(graph, source, q, client)
        new = runtime.answer_candidate(graph, source, q, client)
        code = (new.get("failure") or {}).get("code")
        row_selection = new.get("comparison_row_selection") or {}
        actual = (new.get("execution") or {}).get("answer")
        former = (old.get("execution") or {}).get("answer")
        if case["expected_cells"]:
            coordinate_match = cells(new) == sorted(case["expected_cells"]) and row_selection.get("status") == "bound"
            if case["cohort"] == "development":
                answer_match, old_match = match(actual, case["reference"]), match(former, case["reference"])
            else:
                answer_match = bool(actual and actual["kind"] == "numeric"
                                    and Decimal(actual["value"]) == Decimal(case["expected_numeric"]))
                old_match = bool(former and former["kind"] == "numeric"
                                 and Decimal(former["value"]) == Decimal(case["expected_numeric"]))
        else:
            coordinate_match = code == "ambiguous_comparison_row"
            answer_match, old_match = actual is None and coordinate_match, None
        return {**case, "status": "tested", "coordinates_ok": coordinate_match,
                "answer_ok": answer_match, "baseline_answer_ok": old_match,
                "baseline_cells": cells(old), "candidate_cells": cells(new), "baseline": old, "candidate": new}

    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(solve, cases))
    finally:
        client.close()
    write_jsonl(OUT / "replay.jsonl", results)
    report = {"release_id": runtime.release_id, "formal_report_sha256": sha(FORMAL / "report.json"),
              "prior_report_sha256": sha(MODULAR / "report.json"), "construction_failures": failures,
              "cohorts": {}, "cases": [{k: row.get(k) for k in ("case_id", "cohort", "status", "expected_cells",
                                                               "baseline_cells", "candidate_cells", "coordinates_ok",
                                                               "answer_ok", "baseline_answer_ok")} for row in results]}
    for key in ("diagnostic", "development"):
        group = [r for r in results if r["cohort"] == key]
        report["cohorts"][key] = {"questions": len(group), "coordinates_ok": sum(bool(r.get("coordinates_ok")) for r in group),
                                  "answer_ok": sum(bool(r.get("answer_ok")) for r in group),
                                  "baseline_answer_ok": sum(bool(r.get("baseline_answer_ok")) for r in group)}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

