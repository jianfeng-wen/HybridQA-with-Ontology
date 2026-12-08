"""Freeze new TAT-QA test questions and build source-only interpretations."""
from collections import Counter
import json
import random

from prepare_formal_evaluation import ROOT, TEST, adapt_context, digest, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/modular_evaluation"
SEED = 121
TARGETS = {
    "measurement_basis": ("76b019e16ffc576e2370a79c5cd2c367", "e97d78d8942ccdd9324f780020f315e7",
                          "b5994c13c89200a1a7f802f19f36ff58"),
    "population_scope": ("31de4c7e3b4a52ae2cc5a7033d2c209f", "af892083cb5823b4e81bc4a18d0162db",
                         "44b549640fa29ce8ac059aab705a1fb7", "17fbe44670010dbf16d6229dbb59500b",
                         "d93af082f3f0bad0c66aef2fbffa59f2"),
    "parallel_periods": ("6752ec0c4b39a73c65f4b16ca9ff6321", "bb6b3c241b6359e3b01d24144e5ef860",
                         "7eb5b75b5eb7f577886026ff68d41111", "78397f662e30f34d390f1950d67067bc",
                         "9dcbfe815efc74d2a48a096973cf2cfd", "9234593ba50142b62d7609a25fa9c6a5"),
}
PROTOCOL = {
    "selection": "Purposive original test questions by wording and context cues. Select controls by seed, same dataset, "
                 "two questions per context. Exclude repeated tables from train, dev or prior experiment sources.",
    "comparison": "Same model and source-only table interpretation. On the candidate graph, share the plan and "
                  "paragraph attempt across incremental arms to attribute changes to the module.",
    "answer_scoring": "Same strict score as the original formal report. Review annotations in a separate source audit.",
    "evidence_scoring": "Exact citation content and gold coordinate hit. A location hit alone does not establish entailment.",
    "arms": ["frozen", "arithmetic", "paragraph", "review"],
}


def prepare():
    prior = set()
    for file in (ROOT / "outputs").rglob("sources.jsonl"):
        if OUT in file.parents or "prepared" in file.parts:
            continue
        prior.update(json.loads(raw)["context_id"].split(":")[1] for raw in file.read_text(encoding="utf-8").splitlines())
    for file in (ROOT / "outputs").rglob("interpretation.json"):
        if OUT not in file.parents:
            prior.add(read(file)["context_id"].split(":")[1])
    records = read(TEST)
    existing = {digest(r["table"]["table"]) for path in paths() for r in read(path)}
    existing.update(digest(r["table"]["table"]) for r in records if r["table"]["uid"] in prior)
    eligible = [r for r in records if r["table"]["uid"] not in prior and digest(r["table"]["table"]) not in existing]
    index = {q["uid"]: (r, q) for r in eligible for q in r["questions"]}
    items, sources, used = [], {}, set()

    def add(row, question, stratum):
        source, qs, _ = adapt_context(row, "test_gold")
        sources[source["context_id"]] = source
        item = next(q for q in qs if q["source_uid"] == question["uid"])
        items.append({**item, "stratum": stratum})

    for label, ids in TARGETS.items():
        for uid in ids:
            if uid not in index:
                print("excluded_target", label, uid, flush=True)
                continue
            row, q = index[uid]
            used.add(digest(row["table"]["table"]))
            add(row, q, label)
    found = Counter(r["stratum"] for r in items)
    if any(found[label] < min(3, len(ids)) for label, ids in TARGETS.items()):
        raise ValueError(f"Insufficient eligible targeted cases: {found}")

    random.Random(SEED).shuffle(eligible)
    for label, kind in (("lookup_control", "span"), ("arithmetic_control", "arithmetic")):
        selected = 0
        for row in eligible:
            key = digest(row["table"]["table"])
            if key in used:
                continue
            matches = sorted((q for q in row["questions"] if q["answer_from"] == "table" and q["answer_type"] == kind),
                             key=lambda q: q["order"])
            if len(matches) < 2:
                continue
            for q in matches[:2]:
                add(row, q, label)
            used.add(key)
            selected += 1
            if selected == 3:
                break
        if selected != 3:
            raise ValueError(f"Insufficient controls: {label}")

    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"split": "test_gold", "seed": SEED, "dataset_sha256": sha(TEST), "protocol": PROTOCOL, "questions": items}
    location = OUT / "sample.json"
    if location.exists() and read(location) != manifest:
        raise ValueError("Locked sample changed")
    save(location, manifest)
    write_jsonl(OUT / "sources.jsonl", sources.values())
    save(OUT / "source_profile.json", {"development": list(sources)})
    print(len(sources), Counter(r["stratum"] for r in items), flush=True)


if __name__ == "__main__":
    prepare()
    construct(OUT)

