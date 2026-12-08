"""Replay seven fixed-candidate failures and validate the new route on fresh reports."""
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_fibo_holdout import CONSTRUCTION, OUT as HOLDOUT, freeze
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.period_reasoning import PROMPT, answer_period_question
from fibo_hybridqa.observation_retrieval import candidate_graph, rank
from fibo_hybridqa.query_planner import answer_question
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, digest, read, save, sha, write_jsonl
from prepare_period_reasoning import CONFIG, OUT
from run_formal_evaluation import graph_citations, read_lines
from score_formal_evaluation import match


def evaluate():
    manifest = read(OUT / "manifest.json")
    if sha(CONFIG) != manifest["config_sha256"]:
        raise ValueError("Fresh question file changed")
    local = [r for r in read_lines(HOLDOUT / "dimension_scoring/scored.jsonl")
             if r["arm"] == "local" and r["full_graph_coverage"] is True and r["observation_only_coverage"] is False]
    if len(local) != 7:
        raise ValueError("Expected seven original diagnostic questions")
    fresh = read(OUT / "graphs.json")
    old_sources = {s["context_id"]: s for s in read_lines(CONSTRUCTION / "sources.jsonl")}
    fresh_source_rows = read_lines(OUT / "sources.jsonl")
    if digest(fresh_source_rows) != manifest["sources_digest"]:
        raise ValueError("Fresh evaluation sources changed")
    new_sources = {s["context_id"]: s for s in fresh_source_rows}
    old_graphs = {tag: read(CONSTRUCTION / "graphs" / f"{tag}.json")["candidate"]
                  for tag in sorted({r["table"] for r in local})}
    top_k = read(HOLDOUT / "manifest.json")["top_k"]
    freeze(OUT / "evaluation_manifest.json", {
        "fresh_manifest_sha256": sha(OUT / "manifest.json"),
        "fixed_trajectories_sha256": sha(HOLDOUT / "dimension_scoring/scored.jsonl"),
        "old_graphs": {k: digest(v) for k, v in old_graphs.items()},
        "new_graphs": {k: digest(v) for k, v in fresh.items()},
        "period_prompt_sha256": digest(PROMPT), "top_k": top_k,
    })
    jobs = []
    for row in local:
        jobs.append(("regression", row["question_id"], row["table"], row["question"], row["gold_cells"],
                     {"answer": row["reference_answer"], "scale": row["reference_scale"]},
                     old_graphs[row["table"]], old_sources[row["context_id"]], row["ranking"], row))
    for table in read(CONFIG)["tables"]:
        cid = "test_gold:" + table["uid"]
        source = new_sources[cid]
        graph = fresh.get(cid, {"context_id": cid, "dimensions": [], "observations": []})
        for row in table["cases"]:
            hits = rank(graph, row["question"], limit=top_k, include_evidence=True)
            jobs.append(("fresh", row["id"], table["tag"], row["question"], row["cells"],
                         {"answer": row["answer"], "scale": ""}, graph, source, hits, None))

    client = ModelClient(dotenv_values(ENV))

    def solve(job):
        cohort, key, table, question, expected, reference, graph, source, hits, prior = job
        view = candidate_graph(graph, hits)
        loc, _ = compact(source)
        baseline = prior if prior is not None else answer_question(view, question, client)
        routed = answer_period_question(view, graph, source, question, client)

        def score(result):
            execution = result.get("execution") or {}
            response = execution.get("answer")
            citations = (result["citations"] if "citations" in result
                         else graph_citations(execution, loc) + execution.get("citations", []))
            valid = {c["location"] for c in citations if c["location"] in loc and c["quote"].strip()
                     and c["quote"] in loc[c["location"]]["text"]}
            return {"answer": response, "correct": match(response, reference), "citations": citations,
                    "all_expected_cited": set(expected) <= valid, "failure": result.get("failure"),
                    "plan": result.get("plan"), "execution": execution}

        pair = {"cohort": cohort, "id": key, "table": table, "question": question,
                "reference": reference, "gold_cells": expected, "candidate_cells": [h["cell_id"] for h in hits],
                "period_route": routed is not None, "baseline": score(baseline),
                "candidate": score(routed if routed is not None else baseline)}
        print(cohort, key, pair["candidate"]["answer"], pair["candidate"]["failure"], flush=True)
        return pair

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(solve, jobs))
    finally:
        client.close()
    write_jsonl(OUT / "traces.jsonl", rows)

    def counts(group):
        return {"questions": len(group), "routed": sum(r["period_route"] for r in group),
                **{arm: {
                    "correct": sum(r[arm]["correct"] for r in group),
                    "correct_with_header_evidence": sum(r[arm]["correct"] and r[arm]["all_expected_cited"]
                                                        for r in group),
                } for arm in ("baseline", "candidate")}}

    cohorts = {cohort: counts([r for r in rows if r["cohort"] == cohort])
               for cohort in ("regression", "fresh")}
    save(OUT / "report.json", {"cohorts": cohorts,
                               "trace_sha256": sha(OUT / "traces.jsonl"),
                               "cases": [{k: r[k] for k in ("cohort", "id", "table", "period_route")} | {
                                   arm: {k: r[arm][k] for k in ("correct", "all_expected_cited", "failure")}
                                   for arm in ("candidate", "baseline")
                               } for r in rows]})
    print(cohorts, flush=True)


if __name__ == "__main__":
    evaluate()
