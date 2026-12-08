"""Construct and evaluate a fresh, source-authored FIBO retrieval benchmark."""
from collections import Counter, defaultdict
import sys

from dotenv import dotenv_values

from evaluate_fibo_holdout import CONSTRUCTION, ONTOLOGY, OUT as PRIOR_QA, freeze
from fibo_hybridqa.candidate.comparison_period_runtime import VERSION, ComparisonPeriodRuntime
from fibo_hybridqa.observation_retrieval import rank
from fibo_hybridqa.ontology import search
from fibo_hybridqa.table_interpretation import build_record, compact, interpret
from prepare_formal_evaluation import ENV, RELEASE, ROOT, TEST, adapt_context, digest, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import construct
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/fibo_independent"
CASES = ROOT / "configs/fibo_independent_cases.json"
MAPPINGS = ROOT / "configs/fibo_independent_mappings.json"
ARMS = ("local", "fibo")


def prepare():
    tables = read(CASES)["tables"]
    prior = {}
    for path in (ROOT / "outputs").rglob("sources.jsonl"):
        if OUT not in path.parents and "prepared" not in path.parts:
            prior.update({r["context_id"].split(":")[1]: r for r in read_lines(path)})
    for path in (ROOT / "outputs").rglob("interpretation.json"):
        if OUT not in path.parents:
            row = read(path)
            prior.setdefault(row["context_id"].split(":")[1], row["source"])
    raw = {r["table"]["uid"]: r for r in read(TEST)}
    duplicate_tables = {digest(r["table"]["table"]) for path in paths() for r in read(path)}
    duplicate_tables.update(digest(raw[uid]["table"]["table"]) for uid in prior if uid in raw)
    sources = []
    for table in tables:
        uid = table["uid"]
        item = raw[uid]
        matrix = digest(item["table"]["table"])
        if uid in prior or matrix in duplicate_tables:
            raise ValueError(f"Previously used table: {uid}")
        duplicate_tables.add(matrix)
        source, _, _ = adapt_context(item, "test_gold")
        loc, _ = compact(source)
        for case in table["cases"]:
            if not all(key in loc and loc[key]["text"].strip() for key in case["gold_cells"]):
                raise ValueError(f"Invalid source evidence: {case['id']}")
        sources.append(source)
    frozen = read(CONSTRUCTION / "manifest.json")
    if any(sha(ROOT / file) != expected for file, expected in frozen["code_sha256"].items()):
        raise ValueError("v8 implementation differs from frozen construction run")
    freeze(OUT / "manifest.json", {
        "cases_sha256": sha(CASES), "dataset_sha256": sha(TEST), "ontology_sha256": sha(ONTOLOGY),
        "sources_digest": digest(sources), "prior_contexts_checked": len(prior), "runtime": VERSION,
        "release_id": frozen["release_id"], "top_k": read(RELEASE)["top_k"],
        "tables": {t["tag"]: s["context_id"] for t, s in zip(tables, sources, strict=True)},
    })
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [s["context_id"] for s in sources]})


def build_graphs():
    manifest = read(OUT / "manifest.json")
    runtime = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))
    if runtime.release_id != manifest["release_id"]:
        raise ValueError("Underlying release changed")
    results = read(OUT / "interpretation/summary.json")["results"]
    tags = {cid: tag for tag, cid in manifest["tables"].items()}
    graphs = {}
    status = []
    for row in results:
        tag = tags[row["context_id"]]
        if row["status"] == "success":
            record = read(OUT / "interpretation" / row["file"])
            _, graph, _ = runtime.build_views(record)
            graphs[tag] = graph
        status.append({**row, "table": tag, "observations": len(graphs.get(tag, {}).get("observations", []))})
    freeze(OUT / "graphs.json", graphs)
    freeze(OUT / "construction.json", {"tables": status})


def retry_failed():
    initial = read(OUT / "construction.json")["tables"]
    failed = {r["context_id"]: r["table"] for r in initial if r["status"] != "success"}
    recovery = OUT / "recovery"
    recovery.mkdir(exist_ok=True)
    source_file = OUT / "sources.jsonl"
    manifest = read(OUT / "manifest.json")
    if digest(read_lines(source_file)) != manifest["sources_digest"]:
        raise ValueError("Locked sources changed")
    graphs = read(OUT / "graphs.json")
    if failed:
        path = recovery / "interpretation"
        profile = recovery / "source_profile.json"
        freeze(profile, {"development": list(failed)})
        if not (path / "summary.json").exists():
            interpret(source_file, profile, "development", path, ENV)
        runtime = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))
        if runtime.release_id != manifest["release_id"]:
            raise ValueError("Underlying release changed")
        retried = read(path / "summary.json")["results"]
        for row in retried:
            if row["status"] == "success":
                record = read(path / row["file"])
                _, graph, _ = runtime.build_views(record)
                graphs[failed[row["context_id"]]] = graph
    else:
        retried = []
    freeze(recovery / "construction_recovery.json", {"initial_failures": [r for r in initial if r["context_id"] in failed],
                                                     "retried": retried})
    freeze(recovery / "graphs.json", graphs)


def audit_mappings(graphs, locations, directory):
    terms = read(ONTOLOGY)["terms"]
    refs = defaultdict(dict)
    items = []
    for review in read(MAPPINGS):
        table, anchor, term = (review[k] for k in ("table", "anchor", "term"))
        source = locations[table][anchor]
        candidates = search(ONTOLOGY, source["text"], 3)
        item = {**review, "source": source["text"], "source_id": source["source_id"],
                "lexical_candidates": candidates}
        graph = graphs.get(table, {})
        if not term:
            items.append({**item, "status": "no_approved_reference"})
            continue
        target, = [t for t in terms if t["iri"].endswith("/" + term)]
        ref = {k: target[k] for k in ("iri", "labels", "definitions")}
        ref["purpose"] = review["purpose"]
        bindings = defaultdict(set)
        for obs in graph.get("observations", []):
            for role in ("metric", "category"):
                for dim_id in obs["bindings"].get(role, []):
                    bindings[dim_id].add(obs["cell_id"].split("c")[0])
        dimensions = [d["id"] for d in graph.get("dimensions", []) if
                      bindings.get(d["id"]) == {anchor.split("c")[0]} and
                      anchor in {e["source"] for e in d.get("evidence", [])}]
        for dim in dimensions:
            refs[table].setdefault(dim, []).append(ref)
        items.append({**item, "reference": ref, "dimension_ids": dimensions,
                      "status": "approved" if dimensions else "unbound_source_reference"})
    freeze(directory / "mapping_review.json", {"items": items})
    return refs, Counter(r["status"] for r in items)


def evaluate(directory=OUT):
    manifest = read(OUT / "manifest.json")
    if sha(CASES) != manifest["cases_sha256"] or sha(ONTOLOGY) != manifest["ontology_sha256"]:
        raise ValueError("Locked cases or ontology changed")
    graphs = read(directory / "graphs.json")
    sources = read_lines(OUT / "sources.jsonl")
    if digest(sources) != manifest["sources_digest"]:
        raise ValueError("Locked sources changed")
    tags = {v: k for k, v in manifest["tables"].items()}
    locations = {tags[s["context_id"]]: compact(s)[0] for s in sources}
    references, mapping_status = audit_mappings(graphs, locations, directory)
    top_k = manifest["top_k"]
    freeze(directory / "ranking_manifest.json", {
        "sample_sha256": sha(OUT / "manifest.json"), "graphs_sha256": sha(directory / "graphs.json"),
        "mappings_sha256": sha(MAPPINGS), "mapping_review_sha256": sha(directory / "mapping_review.json"),
        "ranker_sha256": sha(ROOT / "src/fibo_hybridqa/observation_retrieval.py"),
    })
    rows, pairs = [], []
    for table in read(CASES)["tables"]:
        tag = table["tag"]
        graph = graphs.get(tag, {"observations": [], "dimensions": []})
        full = {o["cell_id"] for o in graph["observations"]}
        for case in table["cases"]:
            gold = set(case["gold_cells"])
            paired = {**case, "table": tag, "missing_from_graph": sorted(gold - full)}
            for arm in ARMS:
                ranked = rank(graph, case["question"], references[tag] if arm == "fibo" else None,
                              len(graph["observations"]), include_evidence=True)
                positions = {r["cell_id"]: i for i, r in enumerate(ranked, 1)}
                scores = {"target_ranks": {cell: positions.get(cell) for cell in sorted(gold)},
                          "top_k_cells": [r["cell_id"] for r in ranked[:top_k]],
                          "all_top_k": gold <= {r["cell_id"] for r in ranked[:top_k]},
                          "any_boost": any(r["fibo_boost"] > 0 for r in ranked)}
                paired[arm] = scores
                rows.append({**case, "table": tag, "arm": arm, "ranking": ranked, **scores})
            left, right = (set(paired[a]["top_k_cells"]) for a in ARMS)
            paired.update(targets_entering_top_k=sorted(gold & (right - left)),
                          targets_leaving_top_k=sorted(gold & (left - right)),
                          top_k_set_changed=left != right)
            pairs.append(paired)

    def counts(items):
        covered = [p for p in items if not p["missing_from_graph"]]
        return {"cases": len(items), "graph_covered": len(covered),
                "full_top_k": {a: sum(p[a]["all_top_k"] for p in items) for a in ARMS},
                "full_recall_gains": sum(not p["local"]["all_top_k"] and p["fibo"]["all_top_k"] for p in covered),
                "full_recall_losses": sum(p["local"]["all_top_k"] and not p["fibo"]["all_top_k"] for p in covered),
                "target_entry_cases": sum(bool(p["targets_entering_top_k"]) for p in covered),
                "target_exit_cases": sum(bool(p["targets_leaving_top_k"]) for p in covered),
                "boost_cases": sum(p["fibo"]["any_boost"] for p in items),
                "top_k_set_changed": sum(p["top_k_set_changed"] for p in items)}

    groups = {g: counts([r for r in pairs if r["group"] == g]) for g in ("rewrite", "scope", "literal")}
    agent_targets = [p["id"] for p in pairs if not p["missing_from_graph"] and
                     (p["targets_entering_top_k"] or p["targets_leaving_top_k"])]
    report = {"top_k": top_k, "mapping_status": dict(mapping_status), "overall": counts(pairs),
              "groups": groups, "agent_trigger_cases": agent_targets, "pairs": pairs}
    write_jsonl(directory / "rankings.jsonl", rows)
    save(directory / "report.json", report)
    print({k: report[k] for k in ("mapping_status", "overall", "groups", "agent_trigger_cases")}, flush=True)


def diagnose():
    recovery = OUT / "recovery"
    report = read(recovery / "report.json")
    if report["agent_trigger_cases"]:
        raise ValueError("Evidence changed. Complete the paired Agent check before using the fallback diagnosis.")
    runtime = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))

    def construction_issues(directory, cid):
        summaries = read(directory / "interpretation/summary.json")["results"]
        row, = [r for r in summaries if r["context_id"] == cid]
        record = read(directory / "interpretation" / row["file"])
        _, details, _ = build_record(record, runtime.schema)
        return {item["cell_id"]: item for item in details["issues"] if item["severity"] == "error"}

    sources = {s["context_id"]: s for s in read_lines(CONSTRUCTION / "sources.jsonl")}
    old = [r for r in read_lines(PRIOR_QA / "scored.jsonl")
           if r["arm"] == "local" and r["diagnosis"] == "construction"]
    roper_cid = next(r["context_id"] for r in old if r["table"] == "roper")
    issues = construction_issues(CONSTRUCTION, roper_cid)
    queue = []
    for row in old:
        cid = row["context_id"]
        graph = read(CONSTRUCTION / "graphs" / f'{row["table"]}.json')["candidate"]
        present = {o["cell_id"] for o in graph["observations"]}
        locations, _ = compact(sources[cid])
        cells = []
        for cell in sorted(set(row["gold_cells"]) - present):
            dimensions = [d["id"] for d in graph["dimensions"]
                          if cell in {e["source"] for e in d["evidence"]}]
            issue = issues.get(cell) if cid == roper_cid else None
            if issue and issue["code"] == "unsupported_scale":
                kind = "amount_scale_unverified"
            elif dimensions:
                kind = "dimension_evidence"
            else:
                raise ValueError(f"Unclassified prior evidence: {row['question_id']} {cell}")
            cells.append({"cell": cell, "quote": locations[cell]["text"], "kind": kind,
                          "dimension_ids": dimensions, "construction_issue": issue})
        queue.append({"question_id": row["question_id"], "table": row["table"], "cells": cells,
                      "diagnosis": "amount_scale_unverified" if any(
                          c["kind"] == "amount_scale_unverified" for c in cells
                      ) else "dimension_evidence_only"})
    manifest = read(OUT / "manifest.json")
    ebitda_issue = construction_issues(OUT, manifest["tables"]["ebitda"])["r2c2"]
    freeze(recovery / "judge_queue.json",
           {"prior_diagnoses": dict(Counter(r["diagnosis"] for r in queue)), "prior_questions": queue,
            "independent_construction_issue": {"case_id": "ebitda_4", **ebitda_issue}})


if __name__ == "__main__":
    command, = sys.argv[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    if command == "build":
        prepare()
        if not (OUT / "interpretation/summary.json").exists():
            construct(OUT)
        build_graphs()
    elif command == "score":
        evaluate()
    elif command == "recover":
        retry_failed()
        evaluate(OUT / "recovery")
        diagnose()
    else:
        raise ValueError("Expected build, score or recover")
