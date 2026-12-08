"""Verify semantic column choices even where printed amounts are equal."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.column_runtime import ColumnRuntime
from fibo_hybridqa.table_interpretation import compact
from prepare_fair_value_columns import OUT
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, digest, read, save, sha, write_jsonl
from prepare_modular_evaluation import OUT as MODULAR
from score_formal_evaluation import gold_by_id

KNOWN = "test_gold:8669cb17eb8f2ee871126d8ce760482b"
DEV = "dev:ee5ecf56-5866-45e3-8fb3-adbb99a9ba3e"
INDEPENDENT = "test_gold:eb68753385d270d4b17f5b370691851a"
CASES = [
    ("total_2019", KNOWN, "What is the total fair value of money market funds as at June 30, 2019",
     "r4c4", "total", "test_gold:111b68edd8ef78f03eb90f93a7e1fbcb"),
    ("level_1_2019", KNOWN, "What is the Level 1 fair value of money market funds as at June 30, 2019?",
     "r4c1", "level_1", None),
    ("total_2018", KNOWN, "What is the total fair value of money market funds as at June 30, 2018?",
     "r7c4", "total", "test_gold:88ad3ad09c49794a4f9eb1e793dddb79"),
    ("level_1_2018", KNOWN, "What is the Level 1 fair value of money market funds as at June 30, 2018?",
     "r7c1", "level_1", None),
    ("development_total", DEV, "What is the total fair value of money market funds as at December 31, 2019?",
     "r3c4", "total", None),
    ("development_level_2", DEV, "What is the Level 2 fair value of money market funds as at December 31, 2019?",
     "r3c2", "level_2", None),
    ("development_missing_level_1", DEV, "What is the Level 1 fair value of money market funds as at December 31, 2019?",
     None, "level_1", None),
    ("independent_level_1", INDEPENDENT, "How much is the level 1 FVPL as at 31 December 2019?",
     "r3c1", "level_1", "test_gold:3ab5a21154cdfa603c0fcd66d909810e"),
    ("independent_total", INDEPENDENT, "What was the total fair value of FVPL as at 31 December 2019?",
     "r3c4", "total", None),
]


def cells(reply):
    return [r["cell_id"] for r in (reply.get("execution") or {}).get("operands", [])]


def main():
    env = dotenv_values(ENV)
    runtime = ColumnRuntime(RELEASE, env)
    path = MODULAR / "interpretation" / digest(KNOWN)[:16] / "interpretation.json"
    files = {KNOWN: path}
    construction_failures = {}
    for row in read(OUT / "interpretation/summary.json")["results"]:
        if row["status"] == "success":
            files[row["context_id"]] = OUT / "interpretation" / row["file"]
        else:
            construction_failures[row["context_id"]] = row
    data = {}
    for cid, filename in files.items():
        record = read(filename)
        _, before, _ = super(ColumnRuntime, runtime).build_views(record)
        _, after, audit = runtime.build_views(record)
        data[cid] = (record["source"], before, after)
        target = OUT / "graphs" / digest(cid)[:16]
        target.mkdir(parents=True, exist_ok=True)
        save(target / "observations.json", after)
        save(target / "column_audit.json", audit["column_roles"])
    save(OUT / "source_smoke.json", data[KNOWN][0])

    gold = gold_by_id()
    client = ModelClient(env)

    def execute(case):
        key, cid, question, expected, role, official = case
        result = {"case_id": key, "context_id": cid, "question": question, "expected_cell": expected,
                  "expected_role": role, "official_question_id": official,
                  "official_gold_cells": sorted(gold[official][1]) if official else []}
        if cid not in data:
            return {**result, "status": "construction_unavailable"}
        source, old, new = data[cid]
        baseline = super(ColumnRuntime, runtime).answer_candidate(old, source, question, client)
        candidate = runtime.answer_candidate(new, source, question, client)
        selected = candidate.get("column_role_selection") or {}
        answer = (candidate.get("execution") or {}).get("answer")
        code = (candidate.get("failure") or {}).get("code")
        expected_raw = compact(source)[0][expected]["text"] if expected else None
        if expected is not None:
            operands = (candidate.get("execution") or {}).get("operands", [])
            passed = (cells(candidate) == [expected] and selected.get("requested_role") == role and bool(answer)
                      and operands[0]["raw_value"] == expected_raw and
                      any(ev["source_id"] == compact(source)[0][expected]["source_id"] and ev["quote"] == expected_raw
                          for ev in operands[0]["evidence"]))
        else:
            passed = code == "no_observation_for_column_role" and selected.get("requested_role") == role
        return {**result, "expected_raw": expected_raw, "status": "tested", "passed": passed, "baseline": baseline,
                "candidate": candidate, "baseline_cells": cells(baseline), "candidate_cells": cells(candidate)}

    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(execute, CASES))
    finally:
        client.close()
    write_jsonl(OUT / "replay.jsonl", results)
    report = {"release_id": runtime.release_id, "prior_report_sha256": sha(MODULAR / "report.json"),
              "formal_report_sha256": sha(FORMAL / "report.json"), "contexts": len(data),
              "construction_failures": construction_failures, "cases": dict(Counter(r["status"] for r in results)),
              "passed": sum(r.get("passed", False) for r in results),
              "coordinates": [{k: row.get(k) for k in ("case_id", "expected_cell", "official_gold_cells",
                                                       "baseline_cells", "candidate_cells", "status", "passed")} for row in results]}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

