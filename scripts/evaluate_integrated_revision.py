"""Compare the integrated candidate and frozen baseline on one locked development sample."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from dotenv import dotenv_values

from evaluate_frozen import FACTORS
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.runtime import CandidateRuntime, VERSION
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.semantic_linking import payload
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, adapt_context, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import OUT, STRATA
from run_formal_evaluation import graph_citations, read_lines
from score_formal_evaluation import gold_by_id, match


def precision_match(answer, gold, strict):
    if strict or not answer or answer["kind"] != "numeric" or gold["answer_type"] != "arithmetic":
        return strict
    if not isinstance(gold["answer"], (str, float)) or not str(gold["answer"]).lstrip("+-").replace(".", "", 1).isdigit():
        return False
    try:
        reference = Decimal(str(gold["answer"]))
        value = Decimal(answer["value"])
        factor = FACTORS.get(gold["scale"])
        if reference.as_tuple().exponent >= 0 or not value.is_finite() or factor is None:
            return False
        quantizer = Decimal(1).scaleb(reference.as_tuple().exponent)
        with localcontext() as ctx:
            ctx.prec = 48
            return (value / factor).quantize(quantizer, rounding=ROUND_HALF_UP) == reference
    except InvalidOperation:
        return False


def from_gold(source, annotation):
    paragraphs = {str(p["order"]): f"p{i}" for i, p in enumerate(source["paragraphs"])}
    cells, text = set(), set()
    for mapping in annotation.get("mappings", []):
        if "table" in mapping:
            r, c = mapping["table"]
            cells.add(f"r{r}c{c}")
        for key in mapping:
            if key.startswith("paragraph_") and key[10:] in paragraphs:
                text.add(paragraphs[key[10:]])
    if not text:
        text.update(paragraphs[key] for value in annotation.get("rel_paragraphs", []) if (key := str(value)) in paragraphs)
    return cells, text


def score(trace, graph, source, annotation, gold_table, gold_text):
    exec_ = trace.get("execution") or {}
    result = exec_.get("answer")
    locations, _ = compact(payload(source))
    by_id = {v["source_id"]: key for key, v in locations.items()}
    cited = graph_citations(exec_, locations)
    for step in exec_.get("steps", []):
        cited.extend({"location": by_id[e["source_id"]], "quote": e["quote"]}
                     for e in step.get("evidence", []) if e["source_id"] in by_id)
    valid = {c["location"] for c in cited if c["location"] in locations and c["quote"].strip()
             and c["quote"] in locations[c["location"]]["text"]}
    operands = {r["cell_id"] for r in exec_.get("operands", [])}
    operands.update(r["cell_id"] for step in exec_.get("steps", []) for lookup in step.get("lookups", [])
                    for r in lookup.get("operands", []))
    observed = {r["cell_id"] for r in graph["observations"]}
    strict = match(result, annotation)
    return {"trace": trace, "strict_match": strict, "precision_match": precision_match(result, annotation, strict),
            "answered": result is not None, "gold_table": sorted(gold_table), "gold_paragraphs": sorted(gold_text),
            "cells_in_graph": sorted(gold_table & observed), "operand_cells": sorted(operands),
            "table_evidence_hits": sorted(valid & gold_table), "paragraph_evidence_hits": sorted(valid & gold_text),
            "valid_citations": sorted(valid)}


def totals(rows):
    report = {"questions": len(rows)}
    for arm in ("frozen", "candidate"):
        items = [r[arm] for r in rows]
        report[arm] = {key: sum(item[key] for item in items) for key in ("strict_match", "precision_match", "answered")}
        for key, gold in (("cells_in_graph", "gold_table"), ("operand_cells", "gold_table"),
                          ("table_evidence_hits", "gold_table"), ("paragraph_evidence_hits", "gold_paragraphs")):
            report[arm][key] = {"eligible": sum(bool(item[gold]) for item in items),
                                "all": sum(bool(item[gold]) and set(item[gold]) <= set(item[key]) for item in items),
                                "any": sum(bool(set(item[key]) & set(item[gold])) for item in items)}
    report["strict_changes"] = {
        "improved": [r["id"] for r in rows if r["candidate"]["strict_match"] and not r["frozen"]["strict_match"]],
        "regressed": [r["id"] for r in rows if r["frozen"]["strict_match"] and not r["candidate"]["strict_match"]]}
    return report


def main():
    env = dotenv_values(ENV)
    runtime = CandidateRuntime(RELEASE, env)
    sample = read(OUT / "dev_sample.json")
    dev = paths()[0]
    if sha(dev) != sample["dataset_sha256"]:
        raise ValueError("Development split changed")
    annotations = {}
    for row in read(dev):
        source, _, gold = adapt_context(row, "dev")
        for item in gold:
            ref = item["annotations"]
            annotations[item["id"]] = (ref, *from_gold(source, ref))

    loaded = {}
    construction = []
    for line in read(OUT / "interpretation/summary.json")["results"]:
        cid = line["context_id"]
        if line["status"] != "success":
            construction.append(line)
            continue
        record = read(OUT / "interpretation" / line["file"])
        original, revised, audit = runtime.build_views(record)
        loaded[cid] = (record["source"], original, revised)
        construction.append({"context_id": cid, "status": "success", **audit})
        folder = OUT / "graphs" / digest(cid)[:16]
        folder.mkdir(parents=True, exist_ok=True)
        save(folder / "observations.json", revised)
        save(folder / "construction_audit.json", audit)

    formal = [r for r in read_lines(FORMAL / "scored_predictions.jsonl")
              if r["arm"] == "frozen_auto" and r["stratum"] == "table_arithmetic"]
    formal_questions = {r["id"]: r for r in read_lines(FORMAL / "questions.jsonl")}
    gold_test = gold_by_id()
    for row in formal:
        cid = row["context_id"]
        if cid not in loaded:
            record = read(FORMAL / "interpretation" / digest(cid)[:16] / "interpretation.json")
            original, revised, _ = runtime.build_views(record)
            loaded[cid] = (record["source"], original, revised)

    client = ModelClient(env)

    def evaluate(job):
        case, baseline = job
        cid, q = case["context_id"], case["question"]
        key = case["id"]
        reference = (annotations if baseline is None else gold_test)[key]
        if cid not in loaded:
            empty = {"observations": []}
            trace = {"execution": None, "failure": {"stage": "construction", "code": "interpretation_unavailable"}}
            one = score(trace, empty, next(s for s in read_lines(OUT / "sources.jsonl") if s["context_id"] == cid), *reference)
            return {**case, "reference": reference[0], "frozen": one, "candidate": one}
        source, original, revised = loaded[cid]
        prior = runtime.answer(original, q, client) if baseline is None else baseline
        proposed = runtime.answer_candidate(revised, source, q, client)
        return {**case, "reference": {k: reference[0][k] for k in ("answer", "scale", "answer_type")},
                "frozen": score(prior, original, source, *reference),
                "candidate": score(proposed, revised, source, *reference)}

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            dev_rows = list(pool.map(evaluate, [(case, None) for case in sample["questions"]]))
            regression = list(pool.map(evaluate, [(formal_questions[row["question_id"]], row["trace"]) for row in formal]))
    finally:
        client.close()
    write_jsonl(OUT / "dev_replay.jsonl", dev_rows)
    write_jsonl(OUT / "test_arithmetic_replay.jsonl", regression)
    write_jsonl(OUT / "construction_audit.jsonl", construction)
    precision_only = {cohort: {arm: [r["id"] for r in rows if r[arm]["precision_match"] and not r[arm]["strict_match"]]
                               for arm in ("frozen", "candidate")}
                      for cohort, rows in (("development", dev_rows), ("test_replay", regression))}
    files = list((ROOT / "src/fibo_hybridqa/candidate").glob("*.py"))
    smoke = read(OUT / "raw_source_smoke.json")
    report = {"release_id": runtime.release_id, "candidate_version": VERSION,
              "candidate_sha256": {p.name: sha(p) for p in sorted(files)},
              "original_formal_report_sha256": sha(FORMAL / "report.json"), "sample_sha256": sha(OUT / "dev_sample.json"),
              "construction": {"contexts": len(construction), "status": dict(Counter(r["status"] for r in construction)),
                               "unit_recoveries": sum(e["status"] == "recovered" for r in construction
                                                      for e in r.get("unit_events", [])),
                               "added_partitions": sum(len(r.get("added_partitions", [])) for r in construction)},
              "raw_source_smoke": {"answer": (smoke["execution"] or {}).get("answer"), "failure": smoke["failure"],
                                   "unit_recoveries": sum(e["status"] == "recovered" for e in
                                                          smoke["construction"].get("unit_events", []))},
              "development_evidence_basis": {"table": "annotated coordinates when available",
                                             "paragraph": "annotated locations or rel_paragraphs"},
              "development": totals(dev_rows), "strata": {s: totals([r for r in dev_rows if r["stratum"] == s]) for s in STRATA},
              "test_arithmetic_replay": totals(regression), "precision_only_matches": precision_only}
    save(OUT / "report.json", report)
    for name in ("raw_source_smoke", "construction", "development", "test_arithmetic_replay"):
        print(name, report[name], flush=True)


if __name__ == "__main__":
    main()

