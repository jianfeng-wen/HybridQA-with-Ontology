"""Run same-budget paired ReAct predictions and score them after all arms finish."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import re
import sys

from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.component_groups import question_groups, with_component_groups
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from fibo_hybridqa.candidate.threshold_react_runtime import ThresholdReActRuntime
from fibo_hybridqa.evidence_coverage import table_dimension_evidence
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, ROOT, digest, read, save, sha, write_jsonl
from prepare_period_reasoning import RELEASE as V12_RELEASE
from prepare_v13_independent import OUT, RELEASE, read_locked
from raw_source_react import ACTIONS as RAW_ACTIONS, PROMPT as RAW_PROMPT, raw_react
from run_formal_evaluation import read_lines
from score_formal_evaluation import gold_by_id, match

ARMS = ("v12", "v13", "raw_react")


def predict():
    manifest, source_rows, questions = read_locked()
    graphs = read(OUT / "graphs.json")
    graph_hash = sha(OUT / "graphs.json")
    if graph_hash != read(OUT / "construction.json")["graphs_sha256"]:
        raise ValueError("Shared constructed graphs changed")
    sources = {s["context_id"]: s for s in source_rows}
    env = dotenv_values(ENV)
    runtime = {"v12": ThresholdReActRuntime(V12_RELEASE, env), "v13": ComponentReActRuntime(RELEASE, env)}
    raw_file = ROOT / "scripts/raw_source_react.py"
    freeze(OUT / "prediction_manifest.json", {
        "sample_sha256": sha(OUT / "manifest.json"), "graphs_sha256": graph_hash,
        "model_config_sha256": runtime["v13"].manifest["model_configuration_sha256"],
        "release_ids": {key: value.release_id for key, value in runtime.items()},
        "raw_prompt_sha256": digest(RAW_PROMPT), "raw_schema_sha256": digest(RAW_ACTIONS.json_schema()),
        "raw_implementation_sha256": sha(raw_file),
    })
    for arm in ARMS:
        (OUT / "predictions" / arm).mkdir(parents=True, exist_ok=True)
    client = ModelClient(env)

    def run(job):
        index, case, arm = job
        path = OUT / "predictions" / arm / f"{index:03d}.json"
        if path.exists():
            cached = read(path)
            if cached["id"] != case["id"] or cached["arm"] != arm:
                raise ValueError("Cached prediction differs from the locked question")
            return cached
        source = sources[case["context_id"]]
        graph = graphs.get(case["context_id"])

        def infer():
            if arm == "raw_react":
                return raw_react(source, case["question"], client, max_tools=manifest["max_tools"],
                                 max_turns=manifest["max_model_turns"])
            if graph is None:
                return {"execution": None, "events": [], "initial_cells": [], "tool_calls": 0,
                        "failure": {"stage": "construction", "code": "interpretation_failed"}}
            return runtime[arm].answer_candidate(graph, source, case["question"], client)

        attempts = []
        result = infer()
        if (result.get("failure") or {}).get("code") == "model_request_error":
            attempts.append(result["failure"])
            result = infer()
        if result["tool_calls"] > manifest["max_tools"] or len(result["events"]) > manifest["max_model_turns"]:
            raise ValueError("Recorded budget exceeded")
        record = {**case, "arm": arm, "trajectory": result, "transport_retries": attempts}
        freeze(path, record)
        print(index, arm, case["stratum"], "answer" if (result["execution"] or {}).get("answer") else
              (result.get("failure") or {}).get("code"), flush=True)
        return record

    jobs = [(i, case, arm) for i, case in enumerate(questions, 1) for arm in ARMS]
    try:
        with ThreadPoolExecutor(max_workers=10) as pool:
            rows = list(pool.map(run, jobs))
    finally:
        client.close()
    write_jsonl(OUT / "predictions.jsonl", rows)


def graph_support(graph, locations, selected=None):
    rows = graph["observations"] if selected is None else [r for r in graph["observations"] if r["cell_id"] in selected]
    dims = table_dimension_evidence(graph, locations, candidate_ids=(
        None if selected is None else {row["id"] for row in rows}
    ))
    by_id = {v["source_id"]: k for k, v in locations.items()}
    supported = {row["cell_id"] for row in rows if row["cell_id"] in locations}
    supported |= {by_id[row["source_id"]] for row in rows if row["source_id"] in by_id}
    supported |= {ev["source"] for row in rows for link in row.get("text_links", [])
                  if link["applicability"] == "direct" and (ev := link["evidence"])["source"] in locations
                  and ev["quote"].strip() and ev["quote"] in locations[ev["source"]]["text"]}
    return supported | dims


def predict_raw_revision():
    from raw_source_react_v2 import ACTIONS, PROMPT, raw_react as revised_raw

    manifest, sources, questions = read_locked()
    by_context = {s["context_id"]: s for s in sources}
    old_path = OUT / "predictions.jsonl"
    prior_rows = {(r["id"], r["arm"]): r for r in read_lines(old_path)}
    directory = OUT / "raw_protocol_revision"
    directory.mkdir(exist_ok=True)
    shards = directory / "predictions"
    shards.mkdir(exist_ok=True)
    freeze(directory / "manifest.json", {"sample_sha256": sha(OUT / "manifest.json"),
                                          "initial_predictions_sha256": sha(old_path),
                                          "prompt_sha256": digest(PROMPT), "schema_sha256": digest(ACTIONS.json_schema()),
                                          "code_sha256": sha(ROOT / "scripts/raw_source_react_v2.py")})
    client = ModelClient(dotenv_values(ENV))

    def solve(item):
        index, case = item
        path = shards / f"{index:03d}.json"
        if path.exists():
            row = read(path)
            if row["id"] != case["id"]:
                raise ValueError("Cached raw question differs")
            return row
        source = by_context[case["context_id"]]
        options = {"max_tools": manifest["max_tools"], "max_turns": manifest["max_model_turns"]}
        result = revised_raw(source, case["question"], client, **options)
        retries = []
        if (result["failure"] or {}).get("code") == "model_request_error":
            retries.append(result["failure"])
            result = revised_raw(source, case["question"], client, **options)
        if result["tool_calls"] > manifest["max_tools"] or len(result["events"]) > manifest["max_model_turns"]:
            raise ValueError("Recorded raw budget exceeded")
        row = {**case, "arm": "raw_react", "trajectory": result, "transport_retries": retries}
        freeze(path, row)
        print(index, "raw_revision", case["stratum"],
              "answer" if result["execution"] else result["failure"]["code"], flush=True)
        return row

    try:
        with ThreadPoolExecutor(max_workers=10) as pool:
            revised = {r["id"]: r for r in pool.map(solve, enumerate(questions, 1))}
    finally:
        client.close()
    write_jsonl(directory / "predictions.jsonl", [
        revised[q["id"]] if arm == "raw_react" else prior_rows[q["id"], arm]
        for q in questions for arm in ARMS
    ])


def score(directory=OUT):
    manifest, source_rows, questions = read_locked()
    sources = {s["context_id"]: s for s in source_rows}
    graphs = read(OUT / "graphs.json")
    pred_path = directory / "predictions.jsonl"
    predictions = read_lines(pred_path)
    expected = {(q["id"], arm) for q in questions for arm in ARMS}
    if len(predictions) != len(expected) or {(r["id"], r["arm"]) for r in predictions} != expected:
        raise ValueError("Incomplete or duplicated predictions")
    if sha(OUT / "graphs.json") != read(OUT / "prediction_manifest.json")["graphs_sha256"]:
        raise ValueError("Graph differs from prediction inputs")
    gold = gold_by_id()
    results, failures = [], []
    table_groups = {cid: with_component_groups(graph, sources[cid]) for cid, graph in graphs.items()}
    for row in predictions:
        annotation, table, prose = gold[row["id"]]
        reference = table | prose
        cid, arm = row["context_id"], row["arm"]
        trace = row["trajectory"]
        execution = trace["execution"] or {}
        answer = execution.get("answer")
        loc, _ = compact(sources[cid])
        citations = execution.get("citations", [])
        valid = {c["location"] for c in citations if c["location"] in loc and c["quote"].strip()
                 and c["quote"] in loc[c["location"]]["text"]}
        correct = match(answer, annotation)
        all_cited = reference <= valid if reference else None
        terminal_code = (trace["failure"] or {}).get("code")
        observations = [e.get("observation", {}) for e in trace["events"]]
        observed_failures = [o["failure"] for o in observations if o.get("failure")]
        visible = (set(trace["initial_cells"])
                   | {cell for obs in observations for cell in obs.get("added_cells", [])}
                   | {cell for obs in observations for cell in obs.get("locations", {})})
        supported = set(loc)
        working = visible
        if arm != "raw_react":
            graph = graphs.get(cid, {"observations": [], "dimensions": []})
            supported = graph_support(graph, loc)
            working = graph_support(graph, loc, visible)
            if arm == "v13" and cid in table_groups:
                groups = question_groups(table_groups[cid], row["question"])
                if len(groups) == 1:
                    component_support = {e["location"] for key in ("members", "anchors", "reconciliation")
                                         for e in groups[0][key]}
                    supported |= component_support
                    working |= component_support
        kind = None
        if not correct or all_cited is False:
            if terminal_code == "model_request_error":
                kind = "transport"
            elif correct:
                kind = "evidence_citation"
            elif arm != "raw_react" and cid not in graphs:
                kind = "construction_unavailable"
            elif arm != "raw_react" and reference and reference - supported:
                kind = "construction_coverage"
            elif reference and reference - working:
                kind = "retrieval_coverage"
            elif observed_failures and observed_failures[-1].get("stage") in {
                "query", "calculation", "threshold_count", "component_list",
            }:
                kind = "tool_execution"
            elif answer is None:
                kind = "agent_control_or_abstention"
            else:
                kind = "answer_mismatch"
        row_out = {"id": row["id"], "context_id": cid, "arm": arm, "stratum": row["stratum"],
                   "reference_answer": annotation["answer"], "reference_scale": annotation["scale"],
                   "gold_cells": sorted(table), "gold_paragraphs": sorted(prose), "answer": answer,
                   "correct": correct, "all_reference_cited": all_cited, "valid_citations": sorted(valid),
                   "graph_missing_gold": sorted(reference - supported) if arm != "raw_react" else None,
                   "working_view_missing_gold": sorted(reference - working),
                   "failure_stage": kind, "terminal_code": terminal_code, "tool_calls": trace["tool_calls"],
                   "model_turns_recorded": len(trace["events"]), "transport_retries": len(row["transport_retries"])}
        results.append(row_out)
        if kind is not None:
            failures.append({**row_out, "question": row["question"], "tool_failures": observed_failures,
                             "terminal_failure": trace["failure"]})

    def totals(rows):
        answered = sum(r["answer"] is not None for r in rows)
        return {"questions": len(rows), "correct": sum(r["correct"] for r in rows),
                "answered": answered, "unanswered": len(rows) - answered,
                "explicit_abstentions": sum(r["terminal_code"] == "abstained" for r in rows),
                "answered_with_valid_citation": sum(r["answer"] is not None and bool(r["valid_citations"]) for r in rows),
                "evidence_annotated": sum(r["all_reference_cited"] is not None for r in rows),
                "correct_and_cited": sum(r["correct"] and r["all_reference_cited"] is True for r in rows),
                "full_table_citation": sum(bool(r["gold_cells"]) and set(r["gold_cells"]) <= set(r["valid_citations"])
                                           for r in rows),
                "table_annotated": sum(bool(r["gold_cells"]) for r in rows),
                "full_paragraph_citation": sum(bool(r["gold_paragraphs"]) and
                                               set(r["gold_paragraphs"]) <= set(r["valid_citations"]) for r in rows),
                "paragraph_annotated": sum(bool(r["gold_paragraphs"]) for r in rows),
                "tools": sum(r["tool_calls"] for r in rows), "model_turns_recorded": sum(r["model_turns_recorded"] for r in rows),
                "transport_retries": sum(r["transport_retries"] for r in rows),
                "failure_stages": dict(Counter(r["failure_stage"] for r in rows if r["failure_stage"])),
                "incorrect_or_unanswered_stages": dict(Counter(r["failure_stage"] for r in rows if not r["correct"]))}

    by_key = {(r["id"], r["arm"]): r for r in results}

    def paired(left, right):
        gained, lost = [], []
        for q in questions:
            key = q["id"]
            before, after = by_key[key, left]["correct"], by_key[key, right]["correct"]
            if after and not before:
                gained.append(key)
            if before and not after:
                lost.append(key)
        return {"left": left, "right": right, "right_only_correct": len(gained), "left_only_correct": len(lost),
                "right_only_ids": gained, "left_only_ids": lost}

    arms = {}
    for arm in ARMS:
        selected = [r for r in results if r["arm"] == arm]
        arms[arm] = {"overall": totals(selected), "strata": {
            key: totals([r for r in selected if r["stratum"] == key]) for key in manifest["questions_by_stratum"]
        }}
    component_audit = []
    for case in questions:
        if case["stratum"] != "components":
            continue
        cid = case["context_id"]
        graph = table_groups.get(cid, {})
        text = case["question"]
        if re.search(r"\bwhich years?\b", text, re.I):
            intent = "period_listing"
        elif re.search(r"\b(?:more|less|greater|fewer) than\s+[$£€]?\d", text, re.I):
            intent = "conditional_component_listing"
        else:
            intent = "component_listing"
        component_audit.append({"id": case["id"], "question": text, "intent": intent,
                                "groups_in_graph": len(graph.get("component_groups", [])),
                                "groups_matched": len(question_groups(graph, text)),
                                "correct": {arm: by_key[case["id"], arm]["correct"] for arm in ARMS}})
    report = {"questions": len(questions), "source_contexts": len(sources), "constructed_contexts": len(graphs),
              "nonempty_graphs": sum(bool(g["observations"]) for g in graphs.values()),
              "sample_sha256": sha(OUT / "manifest.json"), "predictions_sha256": sha(pred_path),
              "score_policy": manifest["policy"], "arms": arms,
              "component_audit": component_audit,
              "paired": [paired("v12", "v13"), paired("raw_react", "v13")]}
    write_jsonl(directory / "scored.jsonl", results)
    write_jsonl(directory / "failure_queue.jsonl", failures)
    save(directory / "report.json", report)
    print({a: r["overall"] for a, r in arms.items()}, flush=True)


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "predict":
        predict()
    elif command == "score":
        score()
    elif command == "run":
        predict()
        score()
    elif command == "raw-revision":
        predict_raw_revision()
        score(OUT / "raw_protocol_revision")
    elif command == "score-revised":
        score(OUT / "raw_protocol_revision")
    else:
        raise ValueError("Expected predict, score, run, raw-revision or score-revised")
