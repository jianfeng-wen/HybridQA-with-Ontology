"""Measure paragraph fallback on replay cases and a fixed fresh development sample."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_integrated_revision import from_gold
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.passage_runtime import ParagraphRuntime
from fibo_hybridqa.candidate.runtime import CandidateRuntime
from fibo_hybridqa.semantic_linking import payload
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, adapt_context, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import OUT as INTEGRATED
from prepare_paragraph_revision import OUT
from run_formal_evaluation import graph_citations, read_lines
from score_formal_evaluation import gold_by_id, match
from fibo_hybridqa.table_interpretation import compact


def grade(reply, gold, source, expected):
    execution = reply.get("execution") or {}
    locations = compact(source)[0]
    valid = {c["location"] for c in graph_citations(execution, locations) if c["location"] in locations
             and c["quote"].strip() and c["quote"] in locations[c["location"]]["text"]}
    selected, recalled = [], set()
    for step in (reply.get("paragraph_attempt") or execution).get("steps", []):
        detail = step.get("paragraph_selection")
        if detail:
            selected.extend(detail["selected"])
            recalled.update(p["candidate_id"] for p in detail["candidates"])
    valid.update(p["candidate_id"] for p in selected if locations[p["candidate_id"]]["text"][p["start"]:p["end"]] == p["span"])
    return {"answer_match": match(execution.get("answer"), gold), "answered": execution.get("answer") is not None,
            "attempted_paragraphs": bool(recalled), "retrieved_gold": sorted(expected & recalled),
            "quoted_gold": sorted(expected & valid), "selected_paragraphs": selected, "trace": reply}


def aggregate(rows):
    counts = {"questions": len(rows), "with_gold_paragraph": sum(bool(r["gold_paragraphs"]) for r in rows)}
    for arm in ("baseline", "candidate"):
        counts[arm] = {key: sum(bool(r[arm][key]) for r in rows) for key in
                       ("answered", "answer_match", "attempted_paragraphs", "retrieved_gold", "quoted_gold")}
    counts["regressions"] = [r["id"] for r in rows if r["baseline"]["answer_match"] and not r["candidate"]["answer_match"]]
    return counts


def main():
    env = dotenv_values(ENV)
    runtime = ParagraphRuntime(RELEASE, env)
    request = read(OUT / "dev_sample.json")
    dev = paths()[0]
    if sha(dev) != request["dataset_sha256"]:
        raise ValueError("Development split changed")
    dev_gold = {}
    for row in read(dev):
        source, _, annotations = adapt_context(row, "dev")
        for a in annotations:
            gold = a["annotations"]
            dev_gold[a["id"]] = (gold, from_gold(source, gold)[1])
    test_gold = gold_by_id()
    sources = {}
    for folder in (FORMAL, INTEGRATED, OUT):
        sources.update({s["context_id"]: payload(s) for s in read_lines(folder / "sources.jsonl")})
    graphs = {}
    issues = []
    for line in read(OUT / "interpretation/summary.json")["results"]:
        cid = line["context_id"]
        if line["status"] == "success":
            _, graphs[cid], _ = runtime.build_views(read(OUT / "interpretation" / line["file"]))
        else:
            issues.append(line)
    fresh = [{**q, "cohort": "fresh"} for q in request["questions"]]
    old_dev = [{"id": r["id"], "context_id": r["context_id"], "question": r["question"],
                "stratum": "text", "cohort": "old_dev", "prior": r["candidate"]["trace"]}
               for r in read_lines(INTEGRATED / "dev_replay.jsonl") if r["stratum"] == "text"]
    old_test = [{"id": r["question_id"], "context_id": r["context_id"], "question": r["trace"]["question"],
                 "stratum": "text", "cohort": "old_test", "prior": r["trace"]}
                for r in read_lines(FORMAL / "scored_predictions.jsonl") if r["arm"] == "frozen_auto" and r["stratum"] == "text"]
    client = ModelClient(env)

    def evaluate(case):
        key, cid, q = case["id"], case["context_id"], case["question"]
        source = sources[cid]
        baseline = case.get("prior")
        if not baseline:
            if cid in graphs:
                baseline = CandidateRuntime.answer_candidate(runtime, graphs[cid], source, q, client)
            else:
                baseline = {"context_id": cid, "question": q, "plan": None, "execution": None,
                            "failure": {"stage": "construction", "code": "interpretation_unavailable"}}
        revised = runtime.extend_with_paragraphs(baseline, source, q, client)
        if case["cohort"] == "old_test":
            gold, _, expected = test_gold[key]
        else:
            gold, expected = dev_gold[key]
        metadata = {k: v for k, v in case.items() if k != "prior"}
        return {**metadata, "reference": {k: gold[k] for k in ("answer", "scale", "answer_type")},
                "gold_paragraphs": sorted(expected), "baseline": grade(baseline, gold, source, expected),
                "candidate": grade(revised, gold, source, expected)}

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(evaluate, fresh + old_dev + old_test))
        empty_case = next(case for case in old_test if (case["prior"]["failure"] or {}).get("code") == "graph_empty")
        source = sources[empty_case["context_id"]]
        smoke = runtime.answer_paragraph_only(source, empty_case["question"], client)
        save(OUT / "paragraph_only_source.json", source)
        save(OUT / "paragraph_only_smoke.json", smoke)
    finally:
        client.close()

    write_jsonl(OUT / "replay.jsonl", rows)
    cohorts = {label: aggregate([r for r in rows if r["cohort"] == label]) for label in ("old_dev", "old_test")}
    cohorts["fresh"] = {label: aggregate([r for r in rows if r["cohort"] == "fresh" and r["stratum"] == label])
                        for label in ("text", "arithmetic_control", "lookup_control")}
    report = {"release_id": runtime.release_id, "original_formal_report_sha256": sha(FORMAL / "report.json"),
              "sample_sha256": sha(OUT / "dev_sample.json"), "cohorts": cohorts,
              "fresh_construction": {"attempts": len(graphs) + len(issues), "successful": len(graphs), "failed": issues},
              "paragraph_only_smoke": {"question": smoke["question"], "answer": smoke["execution"]["answer"],
                                       "failure": smoke["failure"]},
              "paragraph_failures": dict(Counter(r["candidate"]["trace"]["paragraph_attempt"]["failure"]["code"] for r in rows
                                                 if r["candidate"]["trace"].get("paragraph_attempt")))}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

