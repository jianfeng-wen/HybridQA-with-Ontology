"""Lock a development sample, then interpret only its table and paragraph content."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import random
from shutil import copyfile

from prepare_formal_evaluation import ENV, ROOT, adapt_context, digest, interpret, paths, read, save, sha, write_jsonl

OUT = ROOT / "outputs/integrated_revision"
SEED = 57
STRATA = {
    "table_arithmetic": lambda q: q["answer_from"] == "table" and q["answer_type"] == "arithmetic",
    "table_lookup": lambda q: q["answer_from"] == "table" and q["answer_type"] == "span",
    "table_text": lambda q: q["answer_from"] == "table-text",
    "text": lambda q: q["answer_from"] == "text",
}
ROUNDING_POLICY = ("Supplementary only: apply to scalar arithmetic results with a decimal reference. Convert candidate "
                   "from base units to annotation scale and round to the displayed decimal places using ROUND_HALF_UP. "
                   "Integer and textual references keep the strict result. No change to published strict scoring.")


def prepare():
    dev, train = paths()
    old_outputs = ROOT / "outputs"
    prior = set()
    for file in old_outputs.rglob("sources.jsonl"):
        if OUT in file.parents or "prepared" in file.parts:
            continue
        prior.update(str(json.loads(line)["context_id"]).split(":")[1] for line in file.read_text(encoding="utf-8").splitlines())
    for file in old_outputs.rglob("interpretation.json"):
        if OUT not in file.parents:
            prior.add(read(file)["context_id"].split(":")[1])
    candidates = read(dev)
    excluded_tables = {digest(r["table"]["table"]) for r in read(train)}
    excluded_tables.update(digest(r["table"]["table"]) for r in candidates if r["table"]["uid"] in prior)
    candidates = [r for r in candidates if digest(r["table"]["table"]) not in excluded_tables]
    random.Random(SEED).shuffle(candidates)
    items, sources, used = [], [], set()
    for name, eligible in STRATA.items():
        count = 0
        for raw in candidates:
            uid = raw["table"]["uid"]
            table_key = digest(raw["table"]["table"])
            if uid in prior or table_key in used:
                continue
            selected = [q["uid"] for q in sorted(raw["questions"], key=lambda q:q["order"]) if eligible(q)]
            if len(selected) < 2:
                continue
            source, questions, _ = adapt_context(raw, "dev")
            sources.append(source)
            used.add(table_key)
            by_id = {q["source_uid"]: q for q in questions}
            items.extend({**by_id[q], "stratum": name} for q in selected[:2])
            count += 2
            if count == 6:
                break
        if count != 6:
            raise ValueError(f"Insufficient fresh cases for {name}: {count}")
    OUT.mkdir(parents=True, exist_ok=True)
    sample = {"split": "dev", "seed": SEED, "dataset_sha256": sha(dev),
              "excluded_prior_context_count": len(prior), "rounding_policy": ROUNDING_POLICY, "questions": items}
    if (OUT / "dev_sample.json").exists() and read(OUT / "dev_sample.json") != sample:
        raise ValueError("Development sample conflicts with saved selection")
    save(OUT / "dev_sample.json", sample)
    write_jsonl(OUT / "sources.jsonl", sources)
    ids = [row["context_id"] for row in sources]
    save(OUT / "source_profile.json", {"development": ids})
    print(len(sources), Counter(row["stratum"] for row in items), flush=True)


def construct(out=OUT):
    directory = out / "interpretation"
    directory.mkdir(exist_ok=True)
    ids = read(out / "source_profile.json")["development"]

    def batch(i):
        folder = directory / f"batch_{i}"
        folder.mkdir(exist_ok=True)
        profile = folder / "profile.json"
        save(profile, {"development": ids[i::4]})
        return folder, interpret(out / "sources.jsonl", profile, "development", folder, ENV)

    rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for folder, summary in pool.map(batch, range(4)):
            for row in summary["results"]:
                if row["status"] == "success":
                    target = directory / row["file"]
                    target.parent.mkdir(exist_ok=True)
                    copyfile(folder / row["file"], target)
                rows.append(row)
    save(directory / "summary.json", {"results": rows})
    print(Counter(row["status"] for row in rows), flush=True)


if __name__ == "__main__":
    prepare()
    construct()

