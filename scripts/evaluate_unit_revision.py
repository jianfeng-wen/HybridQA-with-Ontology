"""Replay monetary construction candidates against source and run held-apart development questions."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.monetary_units import observation_views
from fibo_hybridqa.frozen_runtime import Runtime
from fibo_hybridqa.schema_workflow import digest
from prepare_arithmetic_revision import OUT as ARITHMETIC
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, paths, read, save, sha, write_jsonl
from prepare_unit_revision import OUT
from run_formal_evaluation import read_lines
from score_formal_evaluation import match


def generate(schema, contexts, source_dir, cohort):
    views, metadata = {}, []
    for cid in sorted(contexts):
        folder = digest(cid)[:16]
        record = read(source_dir / "interpretation" / folder / "interpretation.json")
        base, candidate, audit = observation_views(record, schema)
        target = OUT / "candidate_graphs" / cohort / folder
        target.mkdir(parents=True, exist_ok=True)
        save(target / "observations.json", candidate)
        save(target / "unit_audit.json", {"context_id": cid, "events": audit})
        views[cid] = (base, candidate)
        metadata.append({"context_id": cid, "folder": target.relative_to(OUT).as_posix(),
                         "baseline_observations": len(base["observations"]),
                         "candidate_observations": len(candidate["observations"]),
                         "recovered": sum(v["status"] == "recovered" for v in audit),
                         "blocked": sum(v["status"] == "blocked" for v in audit)})
    return views, metadata


def main():
    env = dotenv_values(ENV)
    runtime = Runtime(RELEASE, env)
    schema = runtime.schema
    manifest = read(OUT / "dev_sample.json")
    dev = paths()[0]
    if sha(dev) != manifest["dataset_sha256"]:
        raise ValueError("Development source changed")
    dev_items = manifest["questions"]
    dev_graphs, dev_meta = generate(schema, {v["context_id"] for v in dev_items}, OUT, "dev")
    missing_cases = [r for r in read_lines(ARITHMETIC / "test_arithmetic_diagnosis.jsonl") if r["missing_cells"]]
    test_graphs, test_meta = generate(schema, {v["context_id"] for v in missing_cases}, FORMAL, "test_diagnostic")
    dev_gold = {f"dev:{q['uid']}": q for ctx in read(dev) for q in ctx["questions"]}
    client = ModelClient(env)

    def dev_case(case):
        graphs = dev_graphs[case["context_id"]]
        details = {}
        gold = dev_gold[case["id"]]
        for name, graph in zip(("frozen", "candidate"), graphs, strict=True):
            trace = runtime.answer(graph, case["question"], client)
            details[name] = {"trace": trace, "correct": match((trace["execution"] or {}).get("answer"), gold)}
        return {**case, **details, "reference": {k: gold[k] for k in ("answer", "scale", "derivation")}}

    def diagnostic(case):
        baseline, candidate = test_graphs[case["context_id"]]
        old = {r["cell_id"] for r in baseline["observations"]}
        new = {r["cell_id"]: r for r in candidate["observations"] if r["cell_id"] not in old}
        requested = set(case["missing_cells"])
        trace = runtime.answer(candidate, case["question"], client)
        answer = (trace["execution"] or {}).get("answer")
        return {"question_id": case["question_id"], "context_id": case["context_id"], "question": case["question"],
                "recovered_cells": {k: {field: new[k][field] for field in ("normalized_value", "currency")}
                                    for k in sorted(requested & new.keys())},
                "still_missing": sorted(requested - new.keys()), "candidate_trace": trace,
                "strict_match": match(answer, case["reference"]), "reference": case["reference"]}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            dev_result = list(pool.map(dev_case, dev_items))
            test_result = list(pool.map(diagnostic, missing_cases))
    finally:
        client.close()
    write_jsonl(OUT / "dev_replay.jsonl", dev_result)
    write_jsonl(OUT / "test_diagnostic.jsonl", test_result)
    report = {"release_id": runtime.release_id, "formal_report_sha256": sha(FORMAL / "report.json"),
              "candidate_rule_sha256": sha(ROOT / "src/fibo_hybridqa/candidate/monetary_units.py"),
              "development": {"contexts": dev_meta, "questions": len(dev_result),
                              "correct": {arm: sum(r[arm]["correct"] for r in dev_result) for arm in ("frozen", "candidate")}},
              "test_diagnostic": {"contexts": test_meta, "questions": len(test_result),
                                  "all_missing_cells_recovered": sum(not r["still_missing"] for r in test_result),
                                  "strict_match": sum(r["strict_match"] for r in test_result),
                                  "failure_codes": dict(Counter((r["candidate_trace"]["failure"] or {}).get("code", "answered")
                                                                for r in test_result))}}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

