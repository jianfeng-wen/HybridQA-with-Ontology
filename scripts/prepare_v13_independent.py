"""Lock a fresh, context-disjoint TAT-QA sample before any model calls."""
from collections import Counter
import random
import re

from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from prepare_formal_evaluation import ENV, ROOT, TEST, adapt_context, digest, paths, read, sha, write_jsonl
from prepare_integrated_revision import construct
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/v13_independent"
RELEASE = ROOT / "outputs/react_judge_round/release.json"
SEED = 137
TARGET = 10
STRATA = ("components", "table_lookup", "table_arithmetic", "text", "hybrid")


def classify(question):
    source, kind = question["answer_from"], question["answer_type"]
    if kind == "multi-span" and source in {"table", "table-text"}:
        if re.search(r"\b(?:components|items|categories|types)\b", question["question"], re.I):
            return "components"
    if source == "table":
        return {"span": "table_lookup", "arithmetic": "table_arithmetic",
                "count": "table_arithmetic"}.get(kind)
    return {"text": "text", "table-text": "hybrid"}.get(source)


def prepare():
    OUT.mkdir(exist_ok=True)
    manifest = OUT / "manifest.json"
    if manifest.exists():
        read_locked()
        return
    prior = {r["context_id"].split(":")[1] for path in (ROOT / "outputs").rglob("sources.jsonl")
             if OUT not in path.parents and "prepared" not in path.parts for r in read_lines(path)}
    prior |= {read(path)["context_id"].split(":")[1] for path in (ROOT / "outputs").rglob("interpretation.json")
              if OUT not in path.parents and "prepared" not in path.parts}
    previous = [r for path in paths() for r in read(path)]
    seen = prior | {r["table"]["uid"] for r in previous}
    raw = read(TEST)
    seen_tables = {digest(r["table"]["table"]) for r in previous}
    seen_tables |= {digest(r["table"]["table"]) for r in raw if r["table"]["uid"] in seen}
    rand = random.Random(SEED)
    rand.shuffle(raw)
    sources, sample = [], []
    for label in STRATA:
        count = 0
        for row in raw:
            uid = row["table"]["uid"]
            table_hash = digest(row["table"]["table"])
            if uid in seen or table_hash in seen_tables:
                continue
            eligible = [q for q in row["questions"] if classify(q) == label]
            if not eligible:
                continue
            rand.shuffle(eligible)
            source, prompts, _ = adapt_context(row, "test_gold")
            prompts_by_uid = {q["source_uid"]: q for q in prompts}
            for q in eligible[:min(2, TARGET - count)]:
                prompt = prompts_by_uid[q["uid"]]
                sample.append({"id": prompt["id"], "context_id": source["context_id"],
                               "question": prompt["question"], "stratum": label})
                count += 1
            sources.append(source)
            seen.add(uid)
            seen_tables.add(table_hash)
            if count == TARGET:
                break
        if count != TARGET:
            raise ValueError(f"Unavailable independent questions for {label}: {count}")
    runtime = ComponentReActRuntime(RELEASE, dotenv_values(ENV))
    write_jsonl(OUT / "sources.jsonl", sources)
    write_jsonl(OUT / "questions.jsonl", sample)
    freeze(OUT / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    freeze(manifest, {"seed": SEED, "split": "test_gold", "dataset_sha256": sha(TEST),
                      "candidate_release_sha256": sha(RELEASE), "candidate_release_id": runtime.release_id,
                      "sources_digest": digest(sources), "questions_digest": digest(sample),
                      "previous_contexts_checked": len(prior), "questions_by_stratum": dict(Counter(
                          r["stratum"] for r in sample)), "unique_contexts": len(sources),
                      "max_tools": 4, "max_model_turns": 6,
                      "policy": "Project strict answer match plus verified citations and fixed gold-coordinate recall."})
    print(len(sources), Counter(r["stratum"] for r in sample), flush=True)


def read_locked():
    manifest = read(OUT / "manifest.json")
    sources = read_lines(OUT / "sources.jsonl")
    questions = read_lines(OUT / "questions.jsonl")
    if (sha(TEST) != manifest["dataset_sha256"] or sha(RELEASE) != manifest["candidate_release_sha256"]
            or digest(sources) != manifest["sources_digest"] or digest(questions) != manifest["questions_digest"]):
        raise ValueError("Locked benchmark inputs changed")
    return manifest, sources, questions


def build():
    prepare()
    if not (OUT / "interpretation/summary.json").exists():
        construct(OUT)
    runtime = ComponentReActRuntime(RELEASE, dotenv_values(ENV))
    graphs = {}
    status = []
    for row in read(OUT / "interpretation/summary.json")["results"]:
        cid = row["context_id"]
        if row["status"] == "success":
            record = read(OUT / "interpretation" / row["file"])
            _, graph, _ = runtime.build_views(record)
            graphs[cid] = graph
        status.append({**row, "observations": len(graphs[cid]["observations"]) if cid in graphs else 0})
    freeze(OUT / "graphs.json", graphs)
    freeze(OUT / "construction.json", {"tables": status, "graphs_sha256": sha(OUT / "graphs.json")})


if __name__ == "__main__":
    build()
