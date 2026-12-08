"""Compare bounded graph ReAct, one tool call and the v10 runtime on pinned cases."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_fibo_holdout import CONSTRUCTION, OUT as HOLDOUT, freeze
from evaluate_period_bindings import OUT as PERIOD_BINDING
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.period_binding_runtime import PeriodBindingRuntime
from fibo_hybridqa.candidate.react_agent import ACTIONS, PROMPT, run_react
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, ROOT, digest, read, save, sha, write_jsonl
from prepare_period_reasoning import OUT as PERIOD_REASONING, RELEASE
from run_formal_evaluation import graph_citations, read_lines
from score_formal_evaluation import match

OUT = ROOT / "outputs/react_agent_pilot/refined_protocol"
CONFIG = ROOT / "configs/react_agent_pilot.json"
MULTI_BUDGET = 4


def evaluate():
    config = read(CONFIG)["cases"]
    env = dotenv_values(ENV)
    v10 = PeriodBindingRuntime(RELEASE, env)
    prior = {r["question_id"]: r for r in read_lines(HOLDOUT / "dimension_scoring/scored.jsonl") if r["arm"] == "local"}
    source_rows = [*read_lines(CONSTRUCTION / "sources.jsonl"), *read_lines(PERIOD_REASONING / "sources.jsonl")]
    sources = {s["context_id"]: s for s in source_rows}
    regression = read(PERIOD_BINDING / "report.json")["primary_case"]
    graphs = {tag: read(CONSTRUCTION / "graphs" / f"{tag}.json")["candidate"]
              for tag in sorted({r["table"] for r in config} - {"financial_summary"})}
    graphs["financial_summary"] = read(PERIOD_BINDING / "comparison_graphs.json")["financial_summary"]["candidate"]
    jobs = []
    for item in config:
        if item.get("source_case") == "period_binding":
            row = {"question": regression["question"], "reference_answer": regression["expected"],
                   "reference_scale": "", "gold_cells": regression["expected_cells"]}
        else:
            row = prior[item["original_id"]]
        jobs.append({**item, "question": row["question"], "reference": {"answer": row["reference_answer"],
                     "scale": row["reference_scale"]}, "expected_cells": row["gold_cells"],
                     "initial_limit": item.get("initial_limit", v10.manifest["top_k"])})
    OUT.mkdir(parents=True, exist_ok=True)
    freeze(OUT / "manifest.json", {"config_sha256": sha(CONFIG), "graphs_sha256": {k: digest(v) for k, v in graphs.items()},
                                   "sources_sha256": {tag: digest(sources[g["context_id"]]) for tag, g in graphs.items()},
                                   "release_id": v10.release_id, "action_schema_sha256": digest(ACTIONS.json_schema()),
                                   "prompt_sha256": digest(PROMPT), "multi_budget": MULTI_BUDGET, "cases": jobs})

    client = ModelClient(env)

    def pilot(job):
        graph = graphs[job["table"]]
        source = sources[graph["context_id"]]
        loc, _ = compact(source)
        question = job["question"]
        baseline = v10.answer_candidate(graph, source, question, client) if job["cohort"] != "stress" else None
        options = {"initial_limit": job["initial_limit"]}
        runs = {arm: run_react(graph, source, question, client, max_tool_calls=limit, **options)
                for arm, limit in (("one_tool", 1), ("react", MULTI_BUDGET))}
        if baseline is not None:
            runs["v10"] = baseline
        arms = {}
        for arm, result in runs.items():
            execution = result["execution"] or {}
            answer = execution.get("answer")
            citations = execution.get("citations", []) if arm != "v10" else (
                graph_citations(execution, loc) + execution.get("citations", []))
            valid = {c["location"] for c in citations if c["location"] in loc and c["quote"].strip()
                     and c["quote"] in loc[c["location"]]["text"]}
            events = result.get("events", [])
            additions = {cell for event in events for cell in event.get("observation", {}).get("added_cells", [])}
            arms[arm] = {"correct": match(answer, job["reference"]), "answer": answer,
                         "all_expected_cited": set(job["expected_cells"]) <= valid,
                         "citations": sorted(valid), "failure": result["failure"],
                         "tool_calls": result.get("tool_calls"), "added_cells": sorted(additions),
                         "final_operand_cells": [o["cell_id"] for o in execution.get("operands", [])],
                         "trajectory": result}
        print(job["id"], {a: (r["correct"], r["tool_calls"], (r["failure"] or {}).get("code"))
                          for a, r in arms.items()}, flush=True)
        return {**job, "arms": arms}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(pilot, jobs))
    finally:
        client.close()
    write_jsonl(OUT / "traces.jsonl", rows)

    def totals(cases, arm):
        results = [c["arms"][arm] for c in cases if arm in c["arms"]]
        return {"questions": len(results), "correct": sum(r["correct"] for r in results),
                "correct_and_cited": sum(r["correct"] and r["all_expected_cited"] for r in results),
                "answered": sum(r["answer"] is not None for r in results),
                "tool_calls": sum(r["tool_calls"] or 0 for r in results) if arm != "v10" else None,
                "failures": dict(Counter(r["failure"]["code"] for r in results if r["failure"]))}

    cohorts = {name: {arm: totals([r for r in rows if r["cohort"] == name], arm)
                      for arm in ("v10", "one_tool", "react")}
               for name in ("standard", "stress", "unsupported")}
    adaptive = []
    for row in rows:
        arm = row["arms"]["react"]
        added_operands = sorted(set(arm["added_cells"]) & set(arm["final_operand_cells"]))
        if arm["correct"] and arm["all_expected_cited"] and added_operands:
            adaptive.append({"id": row["id"], "cohort": row["cohort"], "added_final_operands": added_operands,
                             "had_tool_failure": any(e.get("observation", {}).get("failure")
                                                     for e in arm["trajectory"]["events"])})
    save(OUT / "report.json", {"cohorts": cohorts, "adaptive_successes": adaptive,
                               "trace_sha256": sha(OUT / "traces.jsonl")})
    print(cohorts, adaptive, flush=True)


if __name__ == "__main__":
    evaluate()
