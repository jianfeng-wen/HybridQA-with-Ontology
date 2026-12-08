"""Freeze original TAT-QA questions and build graphs from the source-only view."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import sys

from dotenv import dotenv_values

from evaluate_frozen import FOOTNOTE, paths, write_jsonl
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.frozen_runtime import Runtime, sha
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import build, interpret

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/formal_evaluation"
RELEASE = ROOT / "outputs/frozen_runtime/release.json"
ENV = ROOT / ".env"
TEST = paths()[0].with_name("tatqa_dataset_test_gold.json")
SPLIT = "test_gold"
STRATA = ("table_lookup", "table_arithmetic", "text", "hybrid_body", "hybrid_footnote")
PROBES = {
    "85c74755d4ccf8eb9167000284c818a9": ["relations"],
    "96001639694bbc41d94c31107a8ae0ea": ["fibo"],
    "8039ea4c8f281b490be3e64dd7aef8e7": ["fibo", "relations"],
    "afe196e1ac486bdab48cad41046bcf08": ["fibo", "relations"],
    "c3f167d0fa69423cf8289b65ff51bfa3": ["relations"],
    "9e911ea40c0dbbf82a7b521e15d35903": ["relations"],
}
POLICY = {
    "answer": "Strict per-question exact match of normalized text/span multisets or comparable scalar values. "
              "Numeric scales thousand/million/billion and percent normalize to base amounts/ratios; "
              "percent tolerance 0.00005 ratio plus floating noise, other numeric tolerance 0.00000001. "
              "No-answer/errors count as misses; case-fold, normalize whitespace and surrounding punctuation in text. "
              "No partial credit and no official TAT-QA EM/F1.",
    "evidence": "Validate evidence quotes verbatim against source coordinates. Report any citation and "
                "gold mapping hits by table/paragraph separately. A hit does not imply complete support.",
    "arms": {"direct": "raw source with same model", "frozen_auto": "unchanged frozen Runtime, automatic graph only",
             "top8_local": "same Runtime on local+evidence-ranked candidates",
             "top8_fibo": "same Runtime and evidence ranking, with audited FIBO reference boosts",
             "reviewed_graph": "same Runtime on graph with separately source-reviewed partitions"},
    "sampling": "8 original questions per stratum with 2 per context where possible, shuffled with seed 42. "
                "One stratum per context. Exclude train and dev UIDs and exact table content. "
                "Six predeclared original questions for targeted controls, outside the 40-question comparison."
}


def stratum(row, q):
    source, kind = q["answer_from"], q["answer_type"]
    if source == "table":
        return {"span": "table_lookup", "arithmetic": "table_arithmetic"}.get(kind)
    if source == "text":
        return "text"
    orders = {str(p["order"]) for p in row["paragraphs"] if FOOTNOTE.match(p["text"])}
    annotated = set(map(str, q["rel_paragraphs"]))
    if source == "table-text" and annotated:
        return "hybrid_footnote" if annotated & orders else "hybrid_body"
    return None


def prepare():
    runtime = Runtime(RELEASE, dotenv_values(ENV))
    previous = [r for path in paths() for r in read(path)]
    uids = {r["table"]["uid"] for r in previous}
    tables = {digest(r["table"]["table"]) for r in previous}
    rows = [r for r in read(TEST) if r["table"]["uid"] not in uids and digest(r["table"]["table"]) not in tables]
    random.Random(42).shuffle(rows)
    used = {r["table"]["uid"] for r in rows if any(q["uid"] in PROBES for q in r["questions"])}
    selected = [(r, q, "targeted", PROBES[q["uid"]]) for r in rows for q in r["questions"] if q["uid"] in PROBES]
    if len(selected) != len(PROBES):
        raise ValueError("A targeted case overlaps train/dev or is absent")
    primary = []
    for label in STRATA:
        count = 0
        for row in rows:
            uid = row["table"]["uid"]
            if uid in used:
                continue
            matches = [q for q in row["questions"] if stratum(row, q) == label]
            if len(matches) < 2:
                continue
            primary.extend((row, q, label, []) for q in sorted(matches, key=lambda q: q["order"])[:2])
            used.add(uid)
            count += 2
            if count == 8:
                break
        if count != 8:
            raise ValueError(f"Insufficient {label} questions: {count}")
    items, sources, prompts = [], {}, []
    for row, q, label, probes in primary + selected:
        source, questions, _ = adapt_context(row, SPLIT)
        cid = source["context_id"]
        record = next(item for item in questions if item["source_uid"] == q["uid"])
        items.append({"question_id": record["id"], "context_id": cid, "stratum": label, "probes": probes})
        sources[cid] = source
        prompts.append(record)
    manifest = {"seed": 42, "dataset_split": SPLIT, "dataset_sha256": sha(TEST), "release_id": runtime.release_id,
                "score_policy": POLICY, "questions": items}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "sample.json"
    if path.exists():
        if read(path) != manifest:
            raise ValueError("Formal sample changed")
    else:
        save(path, manifest)
    write_jsonl(OUT / "sources.jsonl", sources.values())
    write_jsonl(OUT / "questions.jsonl", prompts)
    save(OUT / "source_profile.json", {"evaluation": list(sources)})
    print(len(sources), Counter(item["stratum"] for item in items), flush=True)


def construct():
    root = OUT / "interpretation"
    root.mkdir(exist_ok=True)
    contexts = read(OUT / "source_profile.json")["evaluation"]
    groups = [contexts[i::6] for i in range(6)]
    def batch(item):
        i, ids = item
        folder = root / f"batch_{i}"
        folder.mkdir(exist_ok=True)
        profile = folder / "profile.json"
        save(profile, {"evaluation": ids})
        return folder, interpret(OUT / "sources.jsonl", profile, "evaluation", folder, ENV)

    from shutil import copyfile
    rows = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for folder, summary in pool.map(batch, enumerate(groups)):
            for row in summary["results"]:
                if row["status"] == "success":
                    target = root / row["file"]
                    target.parent.mkdir(exist_ok=True)
                    copyfile(folder / row["file"], target)
                rows.append(row)
            print(folder.name, Counter(row["status"] for row in summary["results"]), flush=True)
    save(OUT / "construction.json", {"results": rows})
    save(root / "summary.json", {"results": rows})
    schema = ROOT / read(RELEASE)["resources"]["schema"]
    build(root, schema, OUT / "graphs")


if __name__ == "__main__":
    {"prepare": prepare, "construct": construct}[sys.argv[1]]()

