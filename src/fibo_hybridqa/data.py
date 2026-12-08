"""Lossless source views and explicitly separated QA supervision."""
import hashlib
import json
from pathlib import Path

FILES = {"train": "tatqa_dataset_train.json", "dev": "tatqa_dataset_dev.json", "test": "tatqa_dataset_test.json", "test_gold": "tatqa_dataset_test_gold.json"}


def adapt_context(raw, split):
    table = raw["table"]
    uid = table["uid"]
    cid = f"{split}:{uid}"
    rows = table["table"]
    if not isinstance(rows, list) or any(not isinstance(row, list) for row in rows):
        raise ValueError(f"Invalid table: {cid}")
    cells = []
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            if not isinstance(value, str):
                raise ValueError(f"Expected raw string cell: {cid}/{i}/{j}")
            cells.append({"id": f"{cid}:cell:{i}:{j}", "row": i, "column": j, "raw_text": value})
    paragraphs = []
    seen = set()
    for p in raw["paragraphs"]:
        if p["uid"] in seen:
            raise ValueError(f"Duplicate paragraph: {cid}/{p['uid']}")
        seen.add(p["uid"])
        paragraphs.append({"id": f"{cid}:paragraph:{p['uid']}", "source_uid": p["uid"], "order": p["order"], "text": p["text"]})
    # Allowlist source fields: questions and all gold annotations are excluded.
    source = {"context_id": cid, "split": split, "table": {"uid": uid, "row_lengths": [len(row) for row in rows], "cells": cells}, "paragraphs": paragraphs}
    questions, supervision = [], []
    for q in raw["questions"]:
        questions.append({"id": f"{split}:{q['uid']}", "source_uid": q["uid"], "context_id": cid, "question": q["question"], "order": q.get("order")})
        supervision.append({"id": f"{split}:{q['uid']}", "context_id": cid, "annotations": {k: v for k, v in q.items() if k not in {"uid", "question", "order"}}})
    return source, questions, supervision


def prepare(dataset, output, split="train", limit=None):
    if split not in FILES:
        raise ValueError("Unknown split")
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    path = Path(dataset) / FILES[split]
    content = path.read_bytes()
    records = json.loads(content)
    output = Path(output) / split
    output.mkdir(parents=True, exist_ok=True)
    if (output / "manifest.json").exists():
        raise FileExistsError(f"Use a fresh output directory: {output}")
    counts = {"contexts": 0, "questions": 0, "cells": 0, "paragraphs": 0}
    seen_contexts, seen_questions = set(), set()
    with (output / "sources.jsonl").open("w", encoding="utf-8") as sf, (output / "questions.jsonl").open("w", encoding="utf-8") as qf, (output / "supervision.jsonl").open("w", encoding="utf-8") as gf:
        for record in records[:limit]:
            source, questions, gold = adapt_context(record, split)
            if source["context_id"] in seen_contexts:
                raise ValueError("Duplicate context ID")
            seen_contexts.add(source["context_id"])
            for q in questions:
                if q["id"] in seen_questions:
                    raise ValueError("Duplicate question ID")
                seen_questions.add(q["id"])
            sf.write(json.dumps(source, ensure_ascii=False) + "\n")
            for row in questions: qf.write(json.dumps(row, ensure_ascii=False) + "\n")
            for row in gold: gf.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts["contexts"] += 1
            counts["questions"] += len(questions)
            counts["cells"] += len(source["table"]["cells"])
            counts["paragraphs"] += len(source["paragraphs"])
    manifest = {"format_version": 1, "split": split, "input": str(path.resolve()), "input_sha256": hashlib.sha256(content).hexdigest(), "limit": limit, "counts": counts, "coordinates": "zero-based; no header/role inference yet", "supervision_policy": "Never pass supervision.jsonl to extraction or inference"}
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
