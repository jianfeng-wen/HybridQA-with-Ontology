"""Lock an evidence-focused sample with no reuse of prior evaluation contexts."""
from collections import Counter
import random

from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.candidate.scoped_evidence_react import evidence_mode
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from prepare_formal_evaluation import ENV, ROOT, TEST, adapt_context, digest, paths, read, sha, write_jsonl
from prepare_integrated_revision import construct
from prepare_scoped_evidence import OUT as PILOT, RELEASE as V13
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/scoped_evidence_independent"
CONFIG = ROOT / "configs/scoped_evidence_independent.json"
V14 = PILOT / "release.json"
SEED = 149
DATASETS = {"test_gold": TEST, "dev": paths()[0], "train": paths()[1]}


def inputs():
    lock = read(OUT / "manifest.json")
    sources, cases = (read_lines(OUT / key) for key in ("sources.jsonl", "questions.jsonl"))
    actual = {"config_sha256": sha(CONFIG), "source_digest": digest(sources), "questions_digest": digest(cases),
              "release_sha256": {"v13": sha(V13), "v14": sha(V14)},
              "dataset_sha256": {key: sha(dataset) for key, dataset in DATASETS.items()}}
    if any(lock[k] != value for k, value in actual.items()):
        raise ValueError("Locked evidence evaluation inputs changed")
    return lock, sources, cases


def prepare():
    OUT.mkdir(exist_ok=True)
    path = OUT / "manifest.json"
    if path.exists():
        inputs()
        return
    prior = {r["context_id"].split(":")[1] for f in (ROOT / "outputs").rglob("sources.jsonl")
             if OUT not in f.parents and "prepared" not in f.parts for r in read_lines(f)}
    prior |= {read(f)["context_id"].split(":")[1] for f in (ROOT / "outputs").rglob("interpretation.json")
              if OUT not in f.parents and "prepared" not in f.parts}
    data = {split: read(file) for split, file in DATASETS.items()}
    indexed = {split: {r["table"]["uid"]: r for r in rows} for split, rows in data.items()}
    known = {digest(r["table"]["table"]) for rows in data.values() for r in rows if r["table"]["uid"] in prior}
    train_content = {digest(r["table"]["table"]) for r in data["train"]}
    train_dev_content = train_content | {digest(r["table"]["table"]) for r in data["dev"]}
    seen_uids, seen_content = set(prior), set(known)
    config = read(CONFIG)
    sources, cases = [], []

    def new(raw, split):
        uid = raw["table"]["uid"]
        hash_ = digest(raw["table"]["table"])
        restricted = train_dev_content if split == "test_gold" else train_content if split == "dev" else set()
        return uid not in seen_uids and hash_ not in seen_content and hash_ not in restricted

    def use(raw, split):
        source, _, _ = adapt_context(raw, split)
        sources.append(source)
        seen_uids.add(raw["table"]["uid"])
        seen_content.add(digest(raw["table"]["table"]))
        return source

    for spec in config["financial"]:
        raw = indexed["train"][spec["uid"]]
        if not new(raw, "train"):
            raise ValueError("A designated finance context overlaps another experiment")
        source = use(raw, "train")
        for tag in ("hybrid", "challenge"):
            question = spec[tag]["question"]
            if evidence_mode(question) != "graph":
                raise ValueError("Finance question does not enter the frozen evidence path")
            cases.append({"id": f"{spec['tag']}:{tag}", "context_id": source["context_id"], "question": question,
                          "kind": tag, "layout": spec["layout"]})
    randomizer = random.Random(SEED)
    for split, quota in config["definitions"].items():
        selected = 0
        rows = list(indexed[split].values())
        randomizer.shuffle(rows)
        for raw in rows:
            if selected >= quota:
                break
            if not new(raw, split) or not 3 <= len(raw["table"]["table"]) < 27:
                continue
            eligible = [q for q in raw["questions"]
                        if q["answer_from"] == "text" and q["answer_type"] == "span"
                        and q["rel_paragraphs"] and evidence_mode(q["question"]) == "definition"]
            if eligible:
                q = eligible[0]
                source = use(raw, split)
                cases.append({"id": str(q["uid"]), "context_id": source["context_id"], "question": q["question"],
                              "kind": "definition", "layout": "dataset_span"})
                selected += 1
        if selected != quota:
            raise ValueError(f"Insufficient fresh definitions in {split}: {selected}")
    counts = dict(Counter(r["kind"] for r in cases))
    if counts != {"definition": 8, "hybrid": 8, "challenge": 8}:
        raise ValueError(f"Unexpected evaluation quotas: {counts}")
    write_jsonl(OUT / "sources.jsonl", sources)
    write_jsonl(OUT / "questions.jsonl", cases)
    freeze(OUT / "source_profile.json", {"development": [s["context_id"] for s in sources]})
    freeze(path, {"config_sha256": sha(CONFIG), "seed": SEED, "source_digest": digest(sources),
                  "questions_digest": digest(cases), "previous_contexts": len(prior),
                  "dataset_sha256": {k: sha(v) for k, v in DATASETS.items()}, "counts": counts,
                  "release_sha256": {"v13": sha(V13), "v14": sha(V14)},
                  "budgets": {"tools": 4, "model_turns": 6}})
    print(len(sources), counts, flush=True)


def build():
    prepare()
    if not (OUT / "interpretation/summary.json").exists():
        construct(OUT)
    runtime = ScopedEvidenceRuntime(V14, dotenv_values(ENV))
    graphs = {}
    for row in read(OUT / "interpretation/summary.json")["results"]:
        if row["status"] == "success":
            record = read(OUT / "interpretation" / row["file"])
            _, graph, _ = runtime.build_views(record)
            graphs[row["context_id"]] = graph
    freeze(OUT / "graphs.json", graphs)


if __name__ == "__main__":
    build()
