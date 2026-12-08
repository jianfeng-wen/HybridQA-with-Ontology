"""Run modular comparison and score the recorded traces against held-apart annotations."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys

from dotenv import dotenv_values

from evaluate_integrated_revision import score as score_trace
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.lookup_review import review_lookup
from fibo_hybridqa.candidate.passage_runtime import ParagraphRuntime
from fibo_hybridqa.candidate.runtime import CandidateRuntime
from fibo_hybridqa.semantic_linking import payload
from prepare_formal_evaluation import ENV, OUT as FORMAL, RELEASE, ROOT, TEST, read, save, sha, write_jsonl
from prepare_modular_evaluation import OUT, TARGETS
from run_formal_evaluation import read_lines
from score_formal_evaluation import gold_by_id

ARMS = ("frozen", "arithmetic", "paragraph", "review")
SOURCE_FILES = [
    *(ROOT / "src/fibo_hybridqa/candidate").glob("*.py"),
    ROOT / "scripts/prepare_modular_evaluation.py",
    ROOT / "scripts/prepare_integrated_revision.py",
    ROOT / "scripts/evaluate_integrated_revision.py",
    ROOT / "scripts/score_formal_evaluation.py",
    ROOT / "scripts/run_formal_evaluation.py",
]


def protocol():
    return {"sample_sha256": sha(OUT / "sample.json"), "sources_sha256": sha(OUT / "sources.jsonl"),
            "release_sha256": sha(RELEASE), "formal_report_sha256": sha(FORMAL / "report.json"),
            "implementation_sha256": {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted([*SOURCE_FILES, ROOT / "scripts/evaluate_modular.py"])}}


def validate_sample():
    sample = read(OUT / "sample.json")
    if sha(TEST) != sample["dataset_sha256"]:
        raise ValueError("Evaluation dataset changed")
    return sample


def run():
    sample = validate_sample()
    lock = protocol()
    target = OUT / "run_manifest.json"
    if target.exists() and read(target) != lock:
        raise ValueError("Run configuration differs from the locked protocol")
    save(target, lock)
    env = dotenv_values(ENV)
    runtime = ParagraphRuntime(RELEASE, env)
    sources = {row["context_id"]: payload(row) for row in read_lines(OUT / "sources.jsonl")}
    building = {}
    for row in read(OUT / "interpretation/summary.json")["results"]:
        cid = row["context_id"]
        if row["status"] == "success":
            original, revised, audit = runtime.build_views(read(OUT / "interpretation" / row["file"]))
            building[cid] = (original, revised, {"status": "success", **audit})
        else:
            building[cid] = (None, None, row)
    client = ModelClient(env)

    def answer(case):
        cid, question = case["context_id"], case["question"]
        original, revised, audit = building[cid]
        source = sources[cid]
        if original is None:
            baseline = {"question": question, "context_id": cid, "execution": None, "plan": None,
                        "failure": {"stage": "construction", "code": "interpretation_unavailable"}}
            arithmetic = baseline
        else:
            baseline = runtime.answer(original, question, client)
            arithmetic = CandidateRuntime.answer_candidate(runtime, revised, source, question, client)
        paragraph = runtime.extend_with_paragraphs(arithmetic, source, question, client)
        reviewed = review_lookup(paragraph, source, question, client)
        return {**case, "construction": audit, "traces": dict(zip(ARMS, (baseline, arithmetic, paragraph, reviewed))),
                "graph_cells": {"frozen": [row["cell_id"] for row in original["observations"]] if original else [],
                                "arithmetic": [row["cell_id"] for row in revised["observations"]] if revised else []}}

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            predictions = list(pool.map(answer, sample["questions"]))
    finally:
        client.close()
    write_jsonl(OUT / "predictions.jsonl", predictions)
    print(len(predictions), Counter(row[2]["status"] for row in building.values()), flush=True)


def evidence_for(trace):
    execution = trace.get("execution") or {}
    return [row for step in execution.get("steps", []) for row in step.get("paragraph_selection", {}).get("selected", [])]


def measure(rows):
    combined = {}
    for arm in ARMS:
        groups = [r["arms"][arm] for r in rows]
        combined[arm] = {"answered": sum(r["answered"] for r in groups),
                         "strict": sum(r["strict_match"] for r in groups)}
        for key, annotation in (("table_evidence_hits", "gold_table"), ("paragraph_evidence_hits", "gold_paragraphs")):
            combined[arm][key] = {"hit": sum(bool(r[key]) for r in groups), "eligible": sum(bool(r[annotation]) for r in groups)}
    return {"questions": len(rows), "arms": combined}


def transition(rows, before, after):
    return {"corrected": [r["id"] for r in rows if not r["arms"][before]["strict_match"] and r["arms"][after]["strict_match"]],
            "regressed": [r["id"] for r in rows if r["arms"][before]["strict_match"] and not r["arms"][after]["strict_match"]]}


def score():
    validate_sample()
    if read(OUT / "run_manifest.json") != protocol():
        raise ValueError("Inputs or scoring code differ from locked run")
    pred = read_lines(OUT / "predictions.jsonl")
    if [r["id"] for r in pred] != [q["id"] for q in read(OUT / "sample.json")["questions"]]:
        raise ValueError("Predictions differ from locked question order")
    gold = gold_by_id()
    sources = {row["context_id"]: payload(row) for row in read_lines(OUT / "sources.jsonl")}
    rows = []
    for case in pred:
        ann, table, paragraphs = gold[case["id"]]
        vals = {}
        for arm, trace in case["traces"].items():
            graph = {"observations": [{"cell_id": c} for c in case["graph_cells"]["frozen" if arm == "frozen" else "arithmetic"]]}
            scored = score_trace(trace, graph, sources[case["context_id"]], ann, table, paragraphs)
            selected = evidence_for(trace)
            scored["paragraph_evidence_hits"] = sorted(paragraphs & (
                set(scored["paragraph_evidence_hits"]) | {rec["candidate_id"] for rec in selected}))
            scored.update(answer=(trace.get("execution") or {}).get("answer"), paragraph_excerpts=selected,
                          route=(trace.get("execution") or {}).get("route"),
                          failure=trace.get("failure"), lookup_review=trace.get("lookup_review"))
            del scored["trace"]
            vals[arm] = scored
        rows.append({**{k: v for k, v in case.items() if k not in {"traces", "graph_cells"}},
                     "annotation": {k: ann[k] for k in ("answer", "scale", "answer_type", "answer_from")},
                     "arms": vals})
    write_jsonl(OUT / "evidence_audit.jsonl", rows)
    reviews = [r["arms"]["review"]["lookup_review"] for r in rows if r["arms"]["review"]["lookup_review"]]
    construction = {r["context_id"]: r["construction"] for r in rows}
    report = {"overall": measure(rows), "targeted": measure([r for r in rows if r["stratum"] in TARGETS]),
              "controls": measure([r for r in rows if r["stratum"] not in TARGETS]),
              "strata": {label: measure([r for r in rows if r["stratum"] == label])
                         for label in dict.fromkeys(r["stratum"] for r in rows)},
              "transitions": {f"{a}_to_{b}": transition(rows, a, b) for a, b in zip(ARMS, ARMS[1:])},
              "review": {"triggered": len(reviews), "status": dict(Counter(r["status"] for r in reviews)),
                         "reason": dict(Counter(r["reason"] for r in reviews))},
              "construction": {"contexts": len(construction), "status": dict(Counter(x["status"] for x in construction.values())),
                               "unit_recoveries": sum(e["status"] == "recovered" for x in construction.values() for e in x.get("unit_events", [])),
                               "added_partitions": sum(len(x.get("added_partitions", [])) for x in construction.values())},
              "run_manifest_sha256": sha(OUT / "run_manifest.json")}
    save(OUT / "report.json", report)
    print(report["overall"], report["review"], report["construction"], flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    score()

