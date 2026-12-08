"""Lock construction rules, source-only holdout selection and predeclared audit labels."""
import json
import re

from dotenv import dotenv_values

from fibo_hybridqa.candidate.comparison_period_runtime import ComparisonPeriodRuntime
from fibo_hybridqa.table_interpretation import candidate, compact
from prepare_formal_evaluation import ENV, RELEASE, ROOT, TEST, adapt_context, digest, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import construct
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/construction_holdout"


def template_signature(source):
    loc, _ = compact(source)
    rows = []
    for idx, width in enumerate(source["table"]["row_lengths"][:4]):
        raw = [loc.get(f"r{idx}c{j}", {}).get("text", "").strip().casefold() for j in range(width)]
        numeric = [x for x in raw[1:] if candidate(x) and not re.fullmatch(r"(?:19|20)\d{2}", x)]
        if len(numeric) >= 2:
            break
        rows.append([re.sub(r"\d+", "#", " ".join(x.split())) for x in raw])
    return digest(rows)


def prepare():
    prior = {}
    for file in (ROOT / "outputs").rglob("sources.jsonl"):
        if OUT not in file.parents and "prepared" not in file.parts:
            prior.update({r["context_id"]: r for r in read_lines(file)})
    for file in (ROOT / "outputs").rglob("interpretation.json"):
        if OUT not in file.parents:
            row = read(file)
            prior.setdefault(row["context_id"], row["source"])
    old_ids = {c.split(":")[1] for c in prior}
    old_headers = {template_signature(row) for row in prior.values()}
    active = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))
    rows = read(TEST)
    train_dev = {digest(r["table"]["table"]) for path in paths() for r in read(path)}
    index = {r["table"]["uid"]: r for r in rows}
    source_rows, sample = [], []
    prev_reports = {name: sha(ROOT / "outputs" / name / "report.json")
                    for name in ("construction_quality", "comparison_periods", "modular_evaluation")}
    labels = read(OUT / "annotations.json")
    for table in labels["tables"]:
        uid = table["uid"]
        record = index[uid]
        if uid in old_ids or digest(record["table"]["table"]) in train_dev:
            raise ValueError(f"Prior or duplicate context {uid}")
        source, _, _ = adapt_context(record, "test_gold")
        key = template_signature(source)
        if key in old_headers:
            raise ValueError(f"Previously seen normalized header template: {table['tag']}")
        matches = []
        for c, p in prior.items():
            evidence = " ".join([v["text"] for v in p["paragraphs"]] + [v["raw_text"] for v in p["table"]["cells"]])
            if any(re.search(r"\b" + re.escape(alias) + r"\b", evidence, re.I) for alias in table["aliases"]):
                matches.append(c)
        if matches:
            raise ValueError(f"Prior reporting-name markers for {table['tag']}: {matches}")
        sample.append({"tag": table["tag"], "context_id": source["context_id"], "header_signature": key,
                       "issuer": table["issuer"], "identity": table["identity"], "issuer_source": table["issuer_source"],
                       "issuer_marker_hits": matches})
        source_rows.append(source)
    output_file = OUT / "sources.jsonl"
    write_jsonl(output_file, source_rows)
    manifest = {"release_id": active.release_id, "dataset_sha256": sha(TEST), "sources_sha256": sha(output_file),
                "annotations_sha256": sha(OUT / "annotations.json"), "prior_contexts": len(prior), "sample": sample,
                "prior_reports": prev_reports, "code_sha256": {p.relative_to(ROOT).as_posix(): sha(p) for p in
                                                               sorted((ROOT / "src/fibo_hybridqa").rglob("*.py"))}}
    lock = OUT / "manifest.json"
    if lock.exists() and read(lock) != manifest:
        raise ValueError("Holdout selection or candidate code changed after freezing")
    save(lock, manifest)
    save(OUT / "source_profile.json", {"development": [r["context_id"] for r in source_rows]})
    print(len(sample), len(prior), flush=True)


if __name__ == "__main__":
    prepare()
    construct(OUT)

