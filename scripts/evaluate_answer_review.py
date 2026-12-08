"""Measure monetary lookup review without changing the baseline plan or answer scoring."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_integrated_revision import from_gold
from evaluate_paragraph_revision import aggregate, grade
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.review_runtime import ReviewRuntime
from fibo_hybridqa.candidate.passage_runtime import ParagraphRuntime
from fibo_hybridqa.semantic_linking import payload
from prepare_answer_review import OUT, GROUPS
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, adapt_context, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import OUT as INTEGRATED
from prepare_paragraph_revision import OUT as PARAGRAPH
from run_formal_evaluation import read_lines


def review_stats(rows):
    answer = aggregate(rows)
    answer["review"] = dict(Counter((r["candidate"]["trace"].get("lookup_review") or {}).get("status", "skipped")
                                     for r in rows))
    answer["reasons"] = dict(Counter(info["reason"] for r in rows if (info := r["candidate"]["trace"].get("lookup_review"))))
    return answer


def main():
    env = dotenv_values(ENV)
    runtime = ReviewRuntime(RELEASE, env)
    manifest = read(OUT / "dev_sample.json")
    dev = paths()[0]
    if sha(dev) != manifest["dataset_sha256"]:
        raise ValueError("Development split changed")
    gold = {}
    for raw in read(dev):
        source, _, labels = adapt_context(raw, "dev")
        for row in labels:
            a = row["annotations"]
            gold[row["id"]] = (a, from_gold(source, a)[1])
    sources = {}
    for folder in (INTEGRATED, PARAGRAPH, OUT):
        sources.update({r["context_id"]: payload(r) for r in read_lines(folder / "sources.jsonl")})
    graphs, issues = {}, []
    for row in read(OUT / "interpretation/summary.json")["results"]:
        cid = row["context_id"]
        if row["status"] == "success":
            _, graphs[cid], _ = runtime.build_views(read(OUT / "interpretation" / row["file"]))
        else:
            issues.append(row)
    text = [r for r in read_lines(PARAGRAPH / "replay.jsonl") if r["cohort"] == "fresh" and r["stratum"] == "text"
            and r["baseline"]["answered"] and not r["baseline"]["answer_match"]]
    old = [{"id": r["id"], "context_id": r["context_id"], "question": r["question"], "cohort": "known_text",
            "prior": r["baseline"]["trace"]} for r in text]
    controls = [{"id": r["id"], "context_id": r["context_id"], "question": r["question"], "cohort": "known_table",
                 "prior": r["candidate"]["trace"]} for r in read_lines(INTEGRATED / "dev_replay.jsonl")
                if r["stratum"] == "table_lookup" and r["candidate"]["strict_match"]]
    fresh = [{**r, "cohort": "fresh"} for r in manifest["questions"]]
    client = ModelClient(env)

    def solve(case):
        cid, q = case["context_id"], case["question"]
        annotation, paragraphs = gold[case["id"]]
        source = sources[cid]
        baseline = case.get("prior")
        if baseline is None:
            if cid in graphs:
                # Both arms use the same plan and any existing paragraph fallback.
                graph_trace = super(ParagraphRuntime, runtime).answer_candidate(graphs[cid], source, q, client)
            else:
                graph_trace = {"context_id": cid, "question": q, "plan": None, "execution": None,
                               "failure": {"stage": "construction", "code": "interpretation_unavailable"}}
            baseline = ParagraphRuntime.extend_with_paragraphs(runtime, graph_trace, source, q, client)
        proposed = runtime.extend_with_paragraphs(baseline, source, q, client) if (baseline.get("execution") or {}).get("answer") else baseline
        return {**{k: v for k, v in case.items() if k != "prior"},
                "reference": {k: annotation[k] for k in ("answer", "scale", "answer_type")},
                "gold_paragraphs": sorted(paragraphs), "baseline": grade(baseline, annotation, source, paragraphs),
                "candidate": grade(proposed, annotation, source, paragraphs)}

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(solve, old + controls + fresh))
    finally:
        client.close()
    write_jsonl(OUT / "replay.jsonl", rows)
    report = {"release_id": runtime.release_id, "original_formal_report_sha256": sha(FORMAL / "report.json"),
              "sample_sha256": sha(OUT / "dev_sample.json"), "fresh_construction": {"successful": len(graphs), "failed": issues},
              "known_text": review_stats([r for r in rows if r["cohort"] == "known_text"]),
              "known_table": review_stats([r for r in rows if r["cohort"] == "known_table"]),
              "fresh": {key: review_stats([r for r in rows if r["cohort"] == "fresh" and r["stratum"] == key])
                        for key in GROUPS}}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

