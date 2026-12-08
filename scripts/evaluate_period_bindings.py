"""Compare annual binding before and after the repair with one interpretation per table."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys

from dotenv import dotenv_values

from evaluate_fibo_holdout import CONSTRUCTION, freeze
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.annual_period_bindings import with_annual_period_bindings
from fibo_hybridqa.candidate.period_binding_runtime import PeriodBindingRuntime
from fibo_hybridqa.candidate.period_reasoning import YEAR, answer_period_question
from fibo_hybridqa.candidate.period_reasoning_runtime import PeriodReasoningRuntime
from fibo_hybridqa.observation_retrieval import candidate_graph, rank
from fibo_hybridqa.query_planner import answer_question
from fibo_hybridqa.table_interpretation import compact, interpret
from prepare_formal_evaluation import ENV, ROOT, digest, read, save, sha, write_jsonl
from prepare_period_reasoning import OUT as PRIOR, RELEASE, prepare
from run_formal_evaluation import graph_citations, read_lines
from score_formal_evaluation import match

OUT = ROOT / "outputs/period_binding"
CONFIG = ROOT / "configs/period_binding_validation.json"
SUPPLEMENT = ROOT / "configs/period_binding_supplement.json"


def records(directory):
    locations = directory / "interpretation"
    output = {}
    for row in read(locations / "summary.json")["results"]:
        output[row["context_id"]] = (locations, row)
    retry = directory / "retry_interpretation"
    retry_file = retry / "summary.json"
    if retry_file.exists():
        for row in read(retry_file)["results"]:
            if row["status"] == "success":
                output[row["context_id"]] = (retry, row)
    return output


def merged_dimension_control(graph, record, checks):
    """Reproduce the initial defect on a fresh graph with correct source-backed year labels."""
    observed = {o["cell_id"]: o for o in graph["observations"]}
    periods = {i for cell, _ in checks for i in observed[cell]["bindings"]["period"]}
    old_dims = [d for d in graph["dimensions"] if d["id"] in periods]
    evidence = []
    for dim in old_dims:
        for item in dim["evidence"]:
            if item not in evidence:
                evidence.append(item)
    injected = {"id": "controlled_merged_annual_period", "kind": "period", "label": "Shared annual period",
                "evidence": evidence, "unit_kind": None, "scale": None}
    altered = {**graph, "dimensions": [*graph["dimensions"], injected],
               "observations": [
        {**row, "bindings": {**row["bindings"], "period": [injected["id"]]}}
        if len(row["bindings"]["period"]) == 1 and row["bindings"]["period"][0] in periods else row
        for row in graph["observations"]
    ]}
    repaired, events = with_annual_period_bindings(altered, record["source"], record["interpretation"])
    rebound = {event["cell_id"]: event["year"] for event in events if event["status"] == "rebound"}
    outcomes = [{"cell_id": cell, "expected_year": year, "recovered_year": rebound.get(cell)} for cell, year in checks]
    if any(item["expected_year"] != item["recovered_year"] for item in outcomes):
        raise ValueError("Controlled graph did not recover the expected periods")
    protected = {o["cell_id"]: o for o in altered["observations"] if o.get("comparison_periods")
                 or o["bindings"]["period"] == observed[o["cell_id"]]["bindings"]["period"]}
    if any(row != protected[row["cell_id"]] for row in repaired["observations"] if row["cell_id"] in protected):
        raise ValueError("Controlled graph changed a cell outside of the merged period")
    return {"checks": outcomes, "rebound_count": len(rebound), "protected_count": len(protected)}


def compare():
    env = dotenv_values(ENV)
    v9, v10 = PeriodReasoningRuntime(RELEASE, env), PeriodBindingRuntime(RELEASE, env)
    old = next(row for row in read_lines(PRIOR / "traces.jsonl") if row["id"] == "financial_summary_2")
    original_cid = "test_gold:930920fe5224bbd051390e4e332fb0cc"
    old_case = {"id": old["id"], "question": old["question"], "answer": old["reference"]["answer"],
                "cells": old["gold_cells"], "period": True}
    checks = [(f"r6c{col}", str(2020 - col)) for col in range(1, 6)]
    regression = {"tag": "financial_summary", "uid": original_cid.split(":")[1], "cases": [old_case],
                  "checks": checks}
    negative = next(t for t in read(CONSTRUCTION / "manifest.json")["sample"] if t["tag"] == "cubic")
    guard = {"tag": "existing_comparisons", "uid": negative["context_id"].split(":")[1],
             "checks": [], "protected": ["r2c3", "r3c3", "r4c3"], "cases": []}
    groups = [(PRIOR, [regression]), (OUT, read(CONFIG)["tables"]),
              (OUT / "supplement", read(SUPPLEMENT)["tables"]), (CONSTRUCTION, [guard])]
    for directory, config in ((OUT, CONFIG), (OUT / "supplement", SUPPLEMENT)):
        if read(directory / "manifest.json")["config_sha256"] != sha(config):
            raise ValueError("Locked question file changed")
    jobs, tables, revisions, controls = [], [], {}, {}
    for directory, specs in groups:
        by_context = records(directory)
        for table in specs:
            tag, uid = table["tag"], table["uid"]
            folder, item = by_context["test_gold:" + uid]
            if item["status"] != "success":
                tables.append({"table": tag, "status": "interpretation_failed", "details": item})
                jobs.extend((case, tag, None, None, None) for case in table["cases"])
                continue
            path = folder / item["file"]
            record = read(path)
            source = record["source"]
            _, baseline, _ = v9.build_views(record)
            _, candidate, audit = v10.build_views(record)
            events = audit["annual_period_binding_events"]
            labels = []
            old_rows, new_rows = ({o["cell_id"]: o for o in g["observations"]} for g in (baseline, candidate))
            if old_rows.keys() != new_rows.keys():
                raise ValueError(f"Numeric observation membership changed: {tag}")
            for cell, before in old_rows.items():
                after = new_rows[cell]
                before_copy, after_copy = [{k: v for k, v in o.items() if k != "comparison_periods"}
                                           for o in (before, after)]
                before_copy["bindings"] = {k: v for k, v in before["bindings"].items() if k != "period"}
                after_copy["bindings"] = {k: v for k, v in after["bindings"].items() if k != "period"}
                if before_copy != after_copy:
                    raise ValueError(f"Non-period observation content changed: {tag} {cell}")
            for cell, year in table["checks"]:
                def found(g, observations):
                    ids = observations.get(cell, {}).get("bindings", {}).get("period", [])
                    return [d for d in g["dimensions"] if d["id"] in ids]
                before, after = found(baseline, old_rows), found(candidate, new_rows)
                verified = len(after) == 1 and YEAR.findall(after[0]["label"]) == [year] and any(
                    ev["source"].endswith("c" + cell.split("c")[-1]) and YEAR.findall(ev["quote"]) == [year]
                    for ev in after[0]["evidence"]
                )
                labels.append({"cell_id": cell, "expected_year": year, "before": before, "after": after,
                               "verified": verified})
            protected = []
            for cell in table.get("protected", []):
                if cell not in old_rows:
                    status = "no_observation"
                else:
                    old_obs, new_obs = old_rows[cell], new_rows[cell]
                    if old_obs["bindings"]["period"] != new_obs["bindings"]["period"]:
                        raise ValueError(f"Comparison observation rebound: {tag} {cell}")
                    status = "bindings_preserved"
                protected.append({"cell_id": cell, "status": status,
                                  "comparison_metadata_changed": old_rows.get(cell, {}).get("comparison_periods")
                                  != new_rows.get(cell, {}).get("comparison_periods")})
            tables.append({"table": tag, "status": "success", "interpretation_sha256": sha(path),
                           "period_events": dict(Counter(e["status"] for e in events)),
                           "observations": len(new_rows), "annual_checks": labels, "protected_columns": protected})
            if tag in {"three_layer", "tax_change", "ppe_footnote"} and labels and all(r["verified"] for r in labels):
                controls[tag] = merged_dimension_control(baseline, record, table["checks"])
            revisions[tag] = {"baseline": baseline, "candidate": candidate, "events": events}
            jobs.extend((case, tag, source, baseline, candidate) for case in table["cases"])
    freeze(OUT / "comparison_graphs.json", revisions)
    client = ModelClient(env)

    def solve(job):
        case, tag, source, baseline, candidate = job
        pair = {"id": case["id"], "table": tag, "question": case["question"], "expected": case["answer"],
                "expected_cells": case["cells"], "period_question": case["period"]}
        if source is None:
            return {**pair, "status": "interpretation_failed"}
        loc, _ = compact(source)
        question = case["question"]
        hits = rank(baseline, question, limit=v9.manifest["top_k"], include_evidence=True)
        if tag == "financial_summary" and [h["cell_id"] for h in hits] != old["candidate_cells"]:
            raise ValueError("Baseline candidate membership differs from prior run")
        pair["candidate_cells"] = [h["cell_id"] for h in hits]
        outcomes = {}
        for arm, graph in (("baseline", baseline), ("candidate", candidate)):
            view = candidate_graph(graph, hits)
            fingerprint = digest([view, graph]) if case["period"] else digest(view)
            if fingerprint not in outcomes:
                result = (answer_period_question(view, graph, source, question, client)
                          if case["period"] else answer_question(view, question, client))
                if result is None:
                    raise ValueError(f"Configured period case did not route: {case['id']}")
                execution = result.get("execution") or {}
                valid = {c["location"] for c in graph_citations(execution, loc) + execution.get("citations", [])
                         if c["location"] in loc and c["quote"].strip() and c["quote"] in loc[c["location"]]["text"]}
                answer = execution.get("answer")
                outcomes[fingerprint] = {"answer": answer,
                                         "correct": match(answer, {"answer": case["answer"], "scale": case.get("scale", "")}),
                                         "evidence_complete": set(case["cells"]) <= valid, "citations": sorted(valid),
                                         "failure": result.get("failure"),
                                         "operand_cells": [obj["cell_id"] for obj in execution.get("operands", [])],
                                         "steps": execution.get("steps", [])}
            pair[arm] = outcomes[fingerprint]
        return {**pair, "status": "paired"}

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            traces = list(pool.map(solve, jobs))
    finally:
        client.close()
    primary = next(row for row in traces if row["table"] == "financial_summary")
    if not (primary["candidate"]["correct"] and primary["candidate"]["evidence_complete"] and
            set(primary["candidate"]["operand_cells"]) == {cell for cell, _ in checks}):
        raise ValueError(f"Five-year regression failed: {primary['candidate']}")
    write_jsonl(OUT / "traces.jsonl", traces)
    save(OUT / "report.json", {"tables": tables, "controlled_merges": controls,
                              "traces_sha256": sha(OUT / "traces.jsonl"),
                              "trace_count": len(traces), "primary_case": primary,
                              "questions": [{k: v for k, v in row.items() if k not in {"candidate_cells"}} for row in traces]})
    print([(r["id"], r["status"], r.get("baseline", {}).get("answer"), r.get("candidate", {}).get("answer"))
           for r in traces], flush=True)


def prepare_inputs():
    prepare(OUT, CONFIG)
    prepare(OUT / "supplement", SUPPLEMENT)
    retry = OUT / "retry_interpretation"
    failed = [r["context_id"] for r in read(OUT / "interpretation/summary.json")["results"] if r["status"] != "success"]
    if failed and not (retry / "summary.json").exists():
        retry.mkdir(exist_ok=True)
        freeze(retry / "profile.json", {"development": failed})
        interpret(OUT / "sources.jsonl", retry / "profile.json", "development", retry, ENV)


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "prepare":
        prepare_inputs()
    elif command == "evaluate":
        compare()
    else:
        raise ValueError("Expected prepare or evaluate")
