"""Lock a passage-qa dev sample and construct common baseline interpretations."""
from collections import Counter
import json
import random

from prepare_formal_evaluation import ENV, ROOT, adapt_context, digest, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/paragraph_revision"
SEED = 92
GROUPS = {"text": (6, lambda q: q["answer_from"] == "text" and q["answer_type"] in {"span", "multi-span"}),
          "arithmetic_control": (2, lambda q: q["answer_from"] == "table" and q["answer_type"] == "arithmetic"),
          "lookup_control": (2, lambda q: q["answer_from"] == "table" and q["answer_type"] == "span")}


def prepare(out=OUT, seed=SEED, groups=GROUPS):
    dev, train = paths()
    prior = set()
    for file in (ROOT / "outputs").rglob("sources.jsonl"):
        if out in file.parents or "prepared" in file.parts:
            continue
        prior.update(json.loads(line)["context_id"].split(":")[1] for line in file.read_text(encoding="utf-8").splitlines())
    for file in (ROOT / "outputs").rglob("interpretation.json"):
        if out not in file.parents:
            prior.add(read(file)["context_id"].split(":")[1])
    rows = read(dev)
    skip = {digest(r["table"]["table"]) for r in read(train)}
    skip.update(digest(r["table"]["table"]) for r in rows if r["table"]["uid"] in prior)
    random.Random(seed).shuffle(rows)
    questions, sources = [], []
    for name, (n, predicate) in groups.items():
        selected = 0
        for row in rows:
            key = digest(row["table"]["table"])
            if key in skip:
                continue
            eligible = [q["uid"] for q in sorted(row["questions"], key=lambda q: q["order"]) if predicate(q)]
            if len(eligible) < 2:
                continue
            source, cases, _ = adapt_context(row, "dev")
            sources.append(source)
            idx = {case["source_uid"]: case for case in cases}
            questions.extend({**idx[uid], "stratum": name} for uid in eligible[:2])
            skip.add(key)
            selected += 1
            if selected == n:
                break
        if selected != n:
            raise ValueError(f"Insufficient {name} contexts")
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"seed": seed, "dataset_sha256": sha(dev), "split": "dev", "questions": questions}
    if (out / "dev_sample.json").exists() and read(out / "dev_sample.json") != manifest:
        raise ValueError("Development sample changed")
    save(out / "dev_sample.json", manifest)
    write_jsonl(out / "sources.jsonl", sources)
    save(out / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    print(Counter(c["stratum"] for c in questions), flush=True)


if __name__ == "__main__":
    prepare()
    construct(OUT)

