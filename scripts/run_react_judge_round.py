"""Run a small train-only Judge round and evaluate a frozen candidate on locked holdout data."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys

from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.component_groups import question_groups, with_component_groups
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from fibo_hybridqa.candidate.threshold_react_runtime import ThresholdReActRuntime
from fibo_hybridqa.evidence_coverage import table_dimension_evidence
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, ROOT, TEST, adapt_context, digest, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import construct
from prepare_period_reasoning import RELEASE
from run_formal_evaluation import read_lines
from score_formal_evaluation import match, text

OUT = ROOT / "outputs/react_judge_round"
CONFIG = ROOT / "configs/react_judge_round.json"
DATASETS = {"train": ("train", paths()[1]), "holdout": ("test_gold", TEST)}


def prepare():
    config = read(CONFIG)
    used = {r["context_id"].split(":")[1] for path in (ROOT / "outputs").rglob("sources.jsonl")
            if OUT not in path.parents and "prepared" not in path.parts for r in read_lines(path)}
    used |= {read(path)["context_id"].split(":")[1] for path in (ROOT / "outputs").rglob("interpretation.json")
             if OUT not in path.parents and "prepared" not in path.parts}
    train_dev_content = {digest(r["table"]["table"]) for path in paths() for r in read(path)}
    previous_test_content = {digest(r["table"]["table"]) for r in read(TEST) if r["table"]["uid"] in used}
    prepared = {}
    for cohort, (split, path) in DATASETS.items():
        folder = OUT / cohort
        folder.mkdir(parents=True, exist_ok=True)
        raw = {r["table"]["uid"]: r for r in read(path)}
        sources, questions = [], []
        for spec in config[cohort]:
            uid = spec["uid"]
            row = raw[uid]
            content = digest(row["table"]["table"])
            if uid in used or (cohort == "holdout" and content in (train_dev_content | previous_test_content)):
                raise ValueError(f"Previously used or duplicate context: {cohort} {uid}")
            source, prompts, _ = adapt_context(row, split)
            q_by_uid = {p["source_uid"]: p for p in prompts}
            by_order = {q["order"]: q["uid"] for q in row["questions"]}
            for i, order in enumerate(spec["orders"]):
                prompt = q_by_uid[by_order[order]]
                questions.append({"case_id": prompt["id"], "table": spec["tag"],
                                  "context_id": source["context_id"], "question": prompt["question"],
                                  "stratum": "components" if i == 0 else "ordinary"})
            used.add(uid)
            sources.append(source)
        prepared[cohort] = {"dataset_sha256": sha(path), "sources_digest": digest(sources),
                            "question_digest": digest(questions), "question_count": len(questions)}
        write_jsonl(folder / "sources.jsonl", sources)
        write_jsonl(folder / "questions.jsonl", questions)
        freeze(folder / "source_profile.json", {"development": [s["context_id"] for s in sources]})
    freeze(OUT / "manifest.json", {"config_sha256": sha(CONFIG), "cohorts": prepared})


def locked_inputs(cohort):
    lock = read(OUT / "manifest.json")
    folder = OUT / cohort
    _, dataset = DATASETS[cohort]
    sources, questions = (read_lines(folder / name) for name in ("sources.jsonl", "questions.jsonl"))
    expected = lock["cohorts"][cohort]
    if (sha(CONFIG) != lock["config_sha256"] or sha(dataset) != expected["dataset_sha256"]
            or digest(sources) != expected["sources_digest"] or digest(questions) != expected["question_digest"]):
        raise ValueError("Locked round inputs changed")
    return folder, sources, questions


def build(cohort):
    folder, _, _ = locked_inputs(cohort)
    if not (folder / "interpretation/summary.json").exists():
        construct(folder)
    runtime = ThresholdReActRuntime(RELEASE, dotenv_values(ENV))
    summaries = read(folder / "interpretation/summary.json")["results"]
    graphs = {}
    for row in summaries:
        if row["status"] == "success":
            record = read(folder / "interpretation" / row["file"])
            _, graph, _ = runtime.build_views(record)
            graphs[row["context_id"]] = graph
    freeze(folder / "graphs.json", graphs)


def predict(cohort, arm, runtime_type=ThresholdReActRuntime, *, release=RELEASE):
    folder, source_rows, questions = locked_inputs(cohort)
    sources = {s["context_id"]: s for s in source_rows}
    graphs = read(folder / "graphs.json")
    env = dotenv_values(ENV)
    runtime = runtime_type(release, env)
    trace_path = folder / f"{arm}_traces.jsonl"
    fingerprint = folder / f"{arm}_execution.json"
    inputs = {"runtime": runtime.version, "release_id": runtime.release_id,
              "graphs_sha256": sha(folder / "graphs.json"), "questions_digest": digest(questions)}
    if trace_path.exists():
        rows = read_lines(trace_path)
        if ([(row["case_id"], row["runtime_version"]) for row in rows]
                != [(case["case_id"], runtime.version) for case in questions]):
            raise ValueError("Cached trajectories differ from this runtime or selection")
        freeze(fingerprint, {**inputs, "traces_sha256": sha(trace_path)})
        return
    client = ModelClient(env)

    def solve(case):
        cid = case["context_id"]
        result = (runtime.answer_candidate(graphs[cid], sources[cid], case["question"], client)
                  if cid in graphs else {"execution": None, "initial_cells": [], "events": [],
                                        "failure": {"stage": "construction", "code": "interpretation_failed"}})
        print(cohort, arm, case["table"], case["stratum"], (result["execution"] or {}).get("answer"),
              (result["failure"] or {}).get("code"), flush=True)
        return {**case, "runtime_version": runtime.version, "arm": arm, "trajectory": result}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            data = list(pool.map(solve, questions))
    finally:
        client.close()
    write_jsonl(trace_path, data)
    freeze(fingerprint, {**inputs, "traces_sha256": sha(trace_path)})


def references(cohort, context_ids):
    split, path = DATASETS[cohort]
    result = {}
    for raw in read(path):
        if f"{split}:{raw['table']['uid']}" not in context_ids:
            continue
        source, _, gold = adapt_context(raw, split)
        paragraphs = {str(p["order"]): f"p{i}" for i, p in enumerate(source["paragraphs"])}
        for row in gold:
            annotation = row["annotations"]
            table, prose = set(), set()
            for mapping in annotation.get("mappings", []):
                if "table" in mapping:
                    r, c = mapping["table"]
                    table.add(f"r{r}c{c}")
                prose.update(paragraphs[key[10:]] for key in mapping if key.startswith("paragraph_")
                             and key[10:] in paragraphs)
            result[row["id"]] = (annotation, table, prose)
    return result


def score(cohort, arm, *, diagnose=False):
    if diagnose and cohort != "train":
        raise ValueError("Judge is only run on training data")
    folder, source_rows, questions = locked_inputs(cohort)
    sources = {r["context_id"]: r for r in source_rows}
    graphs = read(folder / "graphs.json")
    gold = references(cohort, sources.keys())
    traces = read_lines(folder / f"{arm}_traces.jsonl")
    if {r["case_id"] for r in traces} != {r["case_id"] for r in questions} or len(traces) != len(questions):
        raise ValueError("Run does not cover all locked questions")
    results, findings = [], []
    for row in traces:
        annotation, table, prose = gold[row["case_id"]]
        cid = row["context_id"]
        loc, _ = compact(sources[cid])
        evidence_policy = "dataset_coordinates" if table or prose else "unavailable"
        if cohort == "train" and row["stratum"] == "components" and annotation["answer_type"] == "multi-span":
            label_hits = [{k for k, v in loc.items() if k.startswith("r") and k.endswith("c0")
                           and text(v["text"]) == text(label)} for label in annotation["answer"]]
            if label_hits and all(len(hits) == 1 for hits in label_hits):
                table = set().union(*label_hits)
                evidence_policy = "training_answers_matched_to_unique_row_labels"
        trace = row["trajectory"]
        execution = trace["execution"] or {}
        valid = {e["location"] for e in execution.get("citations", []) if e["location"] in loc
                 and e["quote"].strip() and e["quote"] in loc[e["location"]]["text"]}
        graph = graphs.get(cid, {"observations": [], "dimensions": []})
        obs = {o["cell_id"]: o["id"] for o in graph["observations"]}
        working = set(trace["initial_cells"]) | {cell for event in trace["events"]
                    for cell in event.get("observation", {}).get("added_cells", [])}
        graph_support = set(obs) | table_dimension_evidence(graph, loc)
        candidate_support = working | table_dimension_evidence(graph, loc,
                                                              candidate_ids={obs[c] for c in working if c in obs})
        answer = execution.get("answer")
        correct = match(answer, annotation)
        evidence_correct = table | prose <= valid if table or prose else None
        scored = {"case_id": row["case_id"], "table": row["table"], "stratum": row["stratum"],
                  "reference_answer": annotation["answer"], "reference_scale": annotation["scale"],
                  "reference_cells": sorted(table), "reference_paragraphs": sorted(prose),
                  "evidence_policy": evidence_policy,
                  "answer": answer, "correct": correct, "all_reference_evidence_cited": evidence_correct,
                  "valid_citations": sorted(valid), "table_graph_coverage": sorted(table & graph_support),
                  "table_candidate_coverage": sorted(table & candidate_support)}
        results.append(scored)
        if diagnose and (not correct or evidence_correct is False):
            failures = [event.get("observation", {}).get("failure") for event in trace["events"]]
            failures = [f for f in failures if f]
            if not graph["observations"]:
                stage, code = "construction", "no_observation_graph"
            elif evidence_policy == "training_answers_matched_to_unique_row_labels" and len(table) >= 2:
                stage, code = "tool", "component_labels_operation_missing"
            elif table - graph_support:
                stage, code = "construction", "reference_not_in_graph"
            elif table - candidate_support:
                stage, code = "retrieval", "reference_not_in_working_view"
            elif failures and failures[-1]["stage"] in {"query", "calculation"}:
                stage, code = "action", failures[-1]["code"]
            else:
                stage, code = ("evidence", "reference_not_cited") if correct else ("agent", "no_verified_answer")
            findings.append({"case_id": row["case_id"], "stage": stage, "code": code,
                             "source_witnesses": [{"location": c, "quote": loc[c]["text"]}
                                                  for c in sorted((table | prose) & loc.keys())],
                             "missing_graph": sorted(table - graph_support),
                             "missing_candidates": sorted(table - candidate_support),
                             "tool_failures": failures, "terminal_failure": trace["failure"]})
    write_jsonl(folder / f"{arm}_scores.jsonl", results)
    result = {"questions": len(results), "correct": sum(r["correct"] for r in results),
              "evidence_scored": sum(r["all_reference_evidence_cited"] is not None for r in results),
              "correct_and_cited": sum(r["correct"] and r["all_reference_evidence_cited"] is True for r in results),
              "by_stratum": {k: {"questions": sum(r["stratum"] == k for r in results),
                                  "correct": sum(r["stratum"] == k and r["correct"] for r in results)}
                             for k in ("components", "ordinary")}}
    if diagnose:
        save(OUT / "diagnoses.json", {"cohort": cohort, "findings": findings,
                                      "counts": dict(Counter(r["code"] for r in findings))})
    save(folder / f"{arm}_summary.json", result)
    return result


def propose():
    diagnosis = read(OUT / "diagnoses.json")
    folder, sources, questions = locked_inputs("train")
    by_context = {r["context_id"]: r for r in sources}
    by_case = {r["case_id"]: r for r in questions}
    graphs = read(folder / "graphs.json")
    accepted = []
    for finding in diagnosis["findings"]:
        if finding["code"] != "component_labels_operation_missing":
            continue
        case = by_case[finding["case_id"]]
        cid = case["context_id"]
        groups = question_groups(with_component_groups(graphs[cid], by_context[cid]), case["question"])
        if len(groups) == 1 and {m["location"] for m in groups[0]["members"]} == {
            e["location"] for e in finding["source_witnesses"]
        }:
            accepted.append({"case_id": finding["case_id"], "members": groups[0]["members"],
                             "reconciliation": groups[0]["reconciliation"]})
    if diagnosis["cohort"] != "train" or len(accepted) < 2:
        raise ValueError("No repeatable source-backed component repair in training traces")
    freeze(OUT / "proposal.json", {"target": "function_catalog", "action": "add", "function": "list_components",
                                   "diagnoses_sha256": sha(OUT / "diagnoses.json"), "replays": accepted})


def regress():
    from evaluate_fibo_holdout import CONSTRUCTION
    from evaluate_period_bindings import OUT as BINDINGS
    from evaluate_react_threshold import OUT as THRESHOLD
    from prepare_period_reasoning import OUT as PERIOD
    from fibo_hybridqa.candidate.react_agent import run_react

    cases = read_lines(THRESHOLD / "traces.jsonl")
    cached = OUT / "regression.jsonl"
    if cached.exists():
        results = read_lines(cached)
        if [r["id"] for r in results] != [r["id"] for r in cases]:
            raise ValueError("Cached regression scope differs")
        return results
    sources = {row["context_id"]: row for d in (CONSTRUCTION, PERIOD, THRESHOLD)
               for row in read_lines(d / "sources.jsonl")}
    graphs = {tag: read(CONSTRUCTION / "graphs" / f"{tag}.json")["candidate"]
              for tag in ("cubic", "gaslog", "support")}
    graphs["financial_summary"] = read(BINDINGS / "comparison_graphs.json")["financial_summary"]["candidate"]
    graphs["bell_wireless"], = read(THRESHOLD / "graphs.json").values()
    client = ModelClient(dotenv_values(ENV))

    def run(row):
        graph = graphs[row["table"]]
        source = sources[graph["context_id"]]
        augmented = with_component_groups(graph, source)
        if question_groups(augmented, row["question"]):
            raise ValueError(f"Unrelated regression entered the new tool: {row['id']}")
        trace = run_react(augmented, source, row["question"], client, initial_limit=row["initial_limit"],
                          enable_threshold_recovery=True, enable_components=True)
        execution = trace["execution"] or {}
        correct = match(execution.get("answer"), row["reference"])
        cited = set(row["expected_cells"]) <= {e["location"] for e in execution.get("citations", [])}
        return {"id": row["id"], "correct": correct, "cited": cited, "trajectory": trace}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run, cases))
    finally:
        client.close()
    write_jsonl(cached, results)
    return results


def accept_and_freeze():
    folder = OUT / "train"
    baseline = read_lines(folder / "baseline_scores.jsonl")
    trial = {r["case_id"]: r for r in read_lines(folder / "trial_scores.jsonl")}
    repaired = [r["case_id"] for r in baseline if not r["correct"] and trial[r["case_id"]]["correct"]
                and trial[r["case_id"]]["all_reference_evidence_cited"] is True]
    regressions = [r["case_id"] for r in baseline if r["correct"] and not trial[r["case_id"]]["correct"]]
    regression = regress()
    failed_controls = [r["id"] for r in regression if not (r["correct"] and r["cited"])]
    decision = {"accepted": len(repaired) >= 2 and not regressions and not failed_controls,
                "repaired_with_evidence": repaired, "regressed_training": regressions,
                "failed_regression_controls": failed_controls, "regression_controls": len(regression)}
    save(OUT / "decision.json", decision)
    if not decision["accepted"]:
        return None
    release = read(RELEASE)
    release["version"] = ComponentReActRuntime.version
    release["training_round"] = {"proposal_sha256": sha(OUT / "proposal.json"),
                                 "decision_sha256": sha(OUT / "decision.json"),
                                 "data_manifest_sha256": sha(OUT / "manifest.json")}
    release["files"].update({p.relative_to(ROOT).as_posix(): sha(p) for p in
                             (ROOT / "src/fibo_hybridqa").rglob("*.py")})
    path = OUT / "release.json"
    freeze(path, release)
    return path


def finish_round():
    propose()
    predict("train", "trial", ComponentReActRuntime)
    trial = score("train", "trial")
    release = accept_and_freeze()
    report = {"training": {"baseline": read(OUT / "train/baseline_summary.json"), "trial": trial},
              "decision": read(OUT / "decision.json")}
    if release is not None:
        build("holdout")
        predict("holdout", "baseline")
        predict("holdout", "frozen", ComponentReActRuntime, release=release)
        report["holdout"] = {arm: score("holdout", arm) for arm in ("baseline", "frozen")}
        report["release_sha256"] = sha(release)
    save(OUT / "report.json", report)
    print(report, flush=True)


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "baseline":
        prepare()
        build("train")
        predict("train", "baseline")
        print(score("train", "baseline", diagnose=True), flush=True)
    elif command == "judge":
        print(score("train", "baseline", diagnose=True), flush=True)
    elif command == "repair":
        finish_round()
    elif command == "run":
        prepare()
        build("train")
        predict("train", "baseline")
        score("train", "baseline", diagnose=True)
        finish_round()
    else:
        raise ValueError("Expected baseline, judge, repair or run")
