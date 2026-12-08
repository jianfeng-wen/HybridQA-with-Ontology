"""Evaluate FIBO reranking on the frozen construction-holdout candidate graphs."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.evidence_coverage import table_dimension_evidence
from fibo_hybridqa.observation_retrieval import candidate_graph, rank
from fibo_hybridqa.ontology import search
from fibo_hybridqa.query_planner import PROMPT, answer_question
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import compact
from prepare_construction_holdout import OUT as CONSTRUCTION
from prepare_formal_evaluation import ENV, RELEASE, ROOT, TEST, adapt_context, read, save, sha, write_jsonl
from run_formal_evaluation import graph_citations, read_lines
from score_formal_evaluation import gold_by_id, match

OUT = ROOT / "outputs/fibo_holdout"
ONTOLOGY = ROOT / "outputs/fibo_index_complete.json"
ARMS = ("local", "fibo")

# Source and definition reviewed before selecting or running any question.
REVIEWS = {
    ("grants", "d_metric_gdfv"): ("FairValue", "broader_reference", "The r1c2 header specifies the valuation date as the grant date."),
    ("cubic", "d_metric_adjusted_ebitda"): ("EarningsBeforeInterestTaxesDepreciationAmortization", "related_reference", "Adjusted EBITDA uses EBITDA as the base measure. The adjustment qualifiers remain local."),
    ("metrocentre", "d_metric_bond"): ("Bond", "underlying_instrument", "The r6c0 line gives the carrying amount of the identified bonds."),
    ("metrocentre", "d_metric_compound"): ("FinancialInstrument", "underlying_instrument", "The r7c0 line identifies a compound financial instrument and reports its carrying amount."),
    ("remuneration", "d_metric_dividends"): ("Dividend", "underlying_distribution", "The r2c0 line and dividends-paid footnote describe amounts distributed to shareholders."),
    ("gaslog", "d_metric_interest_income"): (None, None, "FIBO Interest is expressed as a rate. The source reports annual interest income in money."),
    ("support", "d_metric_grossmargin"): (None, None, "FIBO Margin describes a credit-rate spread. The source reports an operating gross margin ratio."),
    ("accounting_basis", "metric_balance"): (None, None, "FIBO Balance is defined under clients and accounts. This column covers several balance sheet items across alternative recognition bases."),
    ("accounting_basis", "cat_inventories"): (None, None, "The lexical Investor candidate concerns investing parties. The source describes inventory in a balance sheet."),
}


def freeze(path, contents):
    if path.exists() and read(path) != contents:
        raise ValueError(f"Frozen input changed: {path.name}")
    if not path.exists():
        save(path, contents)


def prepare():
    construction = read(CONSTRUCTION / "manifest.json")
    if sha(TEST) != construction["dataset_sha256"]:
        raise ValueError("TAT-QA data changed since construction")
    sources = {s["context_id"]: s for s in read_lines(CONSTRUCTION / "sources.jsonl")}
    if sha(CONSTRUCTION / "sources.jsonl") != construction["sources_sha256"]:
        raise ValueError("Construction sources changed")
    tags = {row["context_id"]: row["tag"] for row in construction["sample"]}
    graphs = {tag: read(CONSTRUCTION / "graphs" / f"{tag}.json")["candidate"] for tag in tags.values()}
    terms = read(ONTOLOGY)["terms"]
    if any(graphs[tag]["context_id"] != cid for cid, tag in tags.items()):
        raise ValueError("Graph and source context differ")
    audit, refs = [], {tag: {} for tag in graphs}
    applied = set()
    for tag, graph in graphs.items():
        bound = {key for o in graph["observations"] for keys in o["bindings"].values() for key in keys}
        for d in graph["dimensions"]:
            if d["kind"] not in {"metric", "category"} or d["id"] not in bound:
                continue
            key = (tag, d["id"])
            hits = search(ONTOLOGY, d["label"], 3)
            row = {"table": tag, "dimension_id": d["id"], "kind": d["kind"], "label": d["label"],
                   "evidence": d["evidence"], "candidates": hits, "status": "unreviewed"}
            if key in REVIEWS:
                applied.add(key)
                term, purpose, reason = REVIEWS[key]
                row.update(status="approved" if term else "no_approved_reference", reason=reason)
                if term:
                    target, = [t for t in terms if t["iri"].endswith("/" + term)]
                    ref = {k: target[k] for k in ("iri", "labels", "definitions")}
                    ref["purpose"] = purpose
                    row["reference"] = ref
                    refs[tag][d["id"]] = [ref]
            audit.append(row)
    if applied != REVIEWS.keys():
        raise ValueError(f"Mapping review dimensions unresolved: {REVIEWS.keys() - applied}")
    freeze(OUT / "mapping_review.json", {"items": audit})

    questions = []
    for raw in read(TEST):
        cid = "test_gold:" + raw["table"]["uid"]
        if cid not in tags:
            continue
        _, prompts, _ = adapt_context(raw, "test_gold")
        raw_by_id = {"test_gold:" + r["uid"]: r for r in raw["questions"]}
        for prompt in prompts:
            source = raw_by_id[prompt["id"]]["answer_from"]
            if source in {"table", "table-text"}:
                questions.append({"question_id": prompt["id"], "question": prompt["question"],
                                  "table": tags[cid], "context_id": cid, "source_group": source})
    top_k = read(RELEASE)["top_k"]
    freeze(OUT / "manifest.json", {
        "construction_manifest_sha256": sha(CONSTRUCTION / "manifest.json"),
        "graph_sha256": {tag: digest(g) for tag, g in graphs.items()},
        "ontology_sha256": sha(ONTOLOGY), "mapping_sha256": sha(OUT / "mapping_review.json"),
        "planner_prompt_sha256": digest(PROMPT), "top_k": top_k, "cases": questions,
        "question_policy": "All official table and table-text questions for the nine frozen graphs.",
    })
    return graphs, sources, refs, questions, top_k


def run(graphs, sources, refs, questions, top_k):
    client = ModelClient(dotenv_values(ENV))

    def solve(case):
        graph = graphs[case["table"]]
        locations, _ = compact(sources[case["context_id"]])
        outcomes = {}
        for arm in ARMS:
            index = refs[case["table"]] if arm == "fibo" else None
            ranking = rank(graph, case["question"], index, top_k, include_evidence=True)
            view = candidate_graph(graph, ranking)
            view_hash = digest(view)
            reused = view_hash in outcomes
            if not reused:
                outcomes[view_hash] = answer_question(view, case["question"], client) if view["observations"] else {
                    "plan": None, "execution": None, "failure": {"stage": "construction", "code": "empty_graph"},
                }
            result = outcomes[view_hash]
            execution = result["execution"] or {}
            yield {**case, **result, "arm": arm, "ranking": ranking, "view_sha256": view_hash,
                   "shared_inference": reused, "answer": execution.get("answer"),
                   "citations": graph_citations(execution, locations)}

    def paired(case):
        pair = list(solve(case))
        print(case["table"], case["question_id"], [r["failure"] and r["failure"]["code"] for r in pair], flush=True)
        return pair

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            traces = [r for pair in pool.map(paired, questions) for r in pair]
    finally:
        client.close()
    write_jsonl(OUT / "traces.jsonl", traces)


def score(graphs, sources, refs, questions, top_k, *, dimension_evidence=True):
    manifest = read(OUT / "manifest.json")
    if sha(TEST) != read(CONSTRUCTION / "manifest.json")["dataset_sha256"]:
        raise ValueError("TAT-QA data changed before scoring")
    gold = gold_by_id()
    traces = read_lines(OUT / "traces.jsonl")
    expected = {(c["question_id"], a) for c in questions for a in ARMS}
    if len(traces) != len(expected) or {(r["question_id"], r["arm"]) for r in traces} != expected:
        raise ValueError("Missing or duplicate traces")
    directory = OUT / "dimension_scoring" if dimension_evidence else OUT
    directory.mkdir(exist_ok=True)
    scored = []
    for r in traces:
        annotation, cells, paragraphs = gold[r["question_id"]]
        graph = graphs[r["table"]]
        full = {o["cell_id"] for o in graph["observations"]}
        loc, _ = compact(sources[r["context_id"]])
        ranked = {h["cell_id"]: i for i, h in enumerate(r["ranking"], start=1)}
        domain = {}
        recalled_cells = set(ranked)
        if dimension_evidence:
            full_dims = table_dimension_evidence(graph, loc)
            candidate_ids = {h["observation_id"] for h in r["ranking"]}
            candidate_dims = table_dimension_evidence(graph, loc, candidate_ids=candidate_ids)
            domain = {"observation_only_coverage": cells <= full if cells else None,
                      "observation_only_recall": cells <= recalled_cells if cells else None,
                      "dimension_evidence_in_graph": sorted((cells & full_dims) - full),
                      "dimension_evidence_in_candidates": sorted((cells & candidate_dims) - recalled_cells)}
            full |= full_dims
            recalled_cells |= candidate_dims
        valid = {c["location"] for c in r["citations"] if c["location"] in loc and
                 c["quote"].strip() and c["quote"] in loc[c["location"]]["text"]}
        complete = cells <= full if cells else None
        recalled = cells <= recalled_cells if cells else None
        selected = cells <= valid if cells else None
        paragraph_hit = bool(paragraphs & valid) if paragraphs else None
        correct = match(r["answer"], annotation)
        if complete is False:
            diagnosis = "construction"
        elif recalled is False:
            diagnosis = "retrieval"
        elif selected is False or paragraph_hit is False:
            diagnosis = "planning_or_evidence"
        elif not correct:
            diagnosis = (r["failure"] or {}).get("stage", "answer_mismatch")
        else:
            diagnosis = None
        scored.append({**r, "gold_cells": sorted(cells), "gold_paragraphs": sorted(paragraphs),
                       "reference_answer": annotation["answer"], "reference_scale": annotation["scale"],
                       "reference_ranks": {k: ranked[k] for k in sorted(cells & ranked.keys())},
                       "full_graph_coverage": complete, "all_reference_recalled": recalled,
                       "all_reference_cited": selected, "paragraph_hit": paragraph_hit,
                       "valid_citations": sorted(valid), "correct": correct, "diagnosis": diagnosis, **domain})
    write_jsonl(directory / "scored.jsonl", scored)

    def counts(rows):
        result = {"questions": len(rows), "table_evidence_questions": sum(bool(r["gold_cells"]) for r in rows),
                "covered": sum(r["full_graph_coverage"] is True for r in rows),
                "recalled": sum(r["all_reference_recalled"] is True for r in rows),
                "cited": sum(r["all_reference_cited"] is True for r in rows),
                "paragraph_questions": sum(r["paragraph_hit"] is not None for r in rows),
                "paragraph_hit": sum(r["paragraph_hit"] is True for r in rows),
                "answered": sum(r["answer"] is not None for r in rows),
                "correct": sum(r["correct"] for r in rows),
                "diagnoses": dict(Counter(r["diagnosis"] for r in rows if r["diagnosis"]))}
        if dimension_evidence:
            result.update(observation_only_covered=sum(r["observation_only_coverage"] is True for r in rows),
                          observation_only_recalled=sum(r["observation_only_recall"] is True for r in rows))
        return result

    by_key = {(r["question_id"], r["arm"]): r for r in scored}
    pairs = []
    for case in questions:
        key = case["question_id"]
        old, new = (by_key[key, a] for a in ARMS)
        local, fibo = ([h["observation_id"] for h in r["ranking"]] for r in (old, new))
        graph = graphs[case["table"]]
        full_ranking = rank(graph, case["question"], refs[case["table"]],
                            len(graph["observations"]), include_evidence=True)
        if full_ranking[:top_k] != new["ranking"]:
            raise ValueError(f"Saved FIBO ranking differs from replay: {key}")
        brief = ("reference_ranks", "all_reference_recalled", "all_reference_cited", "correct", "diagnosis")
        pairs.append({**case, **{r["arm"]: {k: r[k] for k in brief} for r in (old, new)},
                      "ranking_changed": local != fibo, "candidate_set_changed": set(local) != set(fibo),
                      "table_has_reviewed_reference": bool(refs[case["table"]]),
                      "boost_anywhere": any(h["fibo_boost"] > 0 for h in full_ranking),
                      "boost_in_top_k": any(h["fibo_boost"] > 0 for h in new["ranking"]),
                      "shared_inference": new["shared_inference"]})
    report = {"top_k": top_k, "manifest_sha256": sha(OUT / "manifest.json"),
              "traces_sha256": sha(OUT / "traces.jsonl"), "graphs": len(manifest["graph_sha256"]),
              "mapping_status": dict(Counter(r["status"] for r in read(OUT / "mapping_review.json")["items"])),
              "arms": {a: counts([r for r in scored if r["arm"] == a]) for a in ARMS},
              "changes": {k: sum(r[k] for r in pairs) for k in
                          ("table_has_reviewed_reference", "boost_anywhere", "ranking_changed",
                           "candidate_set_changed", "boost_in_top_k", "shared_inference")},
              "pairs": pairs}
    if dimension_evidence:
        report["coverage_policy"] = "Table observations and source-verified structural dimensions. Candidate coverage requires a bound dimension."
    save(directory / "report.json", report)
    print(report["mapping_status"], report["arms"], report["changes"], flush=True)


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command not in {"prepare", "run", "score", "score-legacy"}:
        raise ValueError("Expected prepare, run, score or score-legacy")
    OUT.mkdir(parents=True, exist_ok=True)
    inputs = prepare()
    if command == "run":
        run(*inputs)
    if command != "prepare":
        score(*inputs, dimension_evidence=command != "score-legacy")
