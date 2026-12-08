"""Prepare three development contexts covering symbol and ISO currency abbreviations."""
from prepare_formal_evaluation import ENV, RELEASE, ROOT, adapt_context, build, interpret, paths, read, save, sha, write_jsonl

OUT = ROOT / "outputs/unit_revision"
TABLES = {
    "b05fde22-386f-442b-a606-0ef9db39ff51": "GBP",
    "a7a7ede0-4575-4ace-8d5b-371db74ef3c1": "dollar_symbol",
    "ba26cd64-e448-4ffb-bfaa-c6ad4760fba7": "USD",
}


def main():
    dev = paths()[0]
    contexts, questions = [], []
    for raw in read(dev):
        uid = raw["table"]["uid"]
        if uid not in TABLES:
            continue
        source, items, _ = adapt_context(raw, "dev")
        contexts.append(source)
        by_id = {q["source_uid"]: q for q in items}
        questions.extend({**by_id[q["uid"]], "notation": TABLES[uid]} for q in raw["questions"]
                         if q["answer_type"] == "arithmetic")
    if len(contexts) != len(TABLES) or not questions:
        raise ValueError("Missing development unit cases")
    OUT.mkdir(parents=True, exist_ok=True)
    sample = {"split": "dev", "dataset_sha256": sha(dev), "questions": questions}
    if (OUT / "dev_sample.json").exists() and read(OUT / "dev_sample.json") != sample:
        raise ValueError("Development sample changed")
    save(OUT / "dev_sample.json", sample)
    write_jsonl(OUT / "sources.jsonl", contexts)
    save(OUT / "source_profile.json", {"development": [s["context_id"] for s in contexts]})
    interpret(OUT / "sources.jsonl", OUT / "source_profile.json", "development", OUT / "interpretation", ENV)
    print(build(OUT / "interpretation", ROOT / read(RELEASE)["resources"]["schema"], OUT / "graphs"), flush=True)


if __name__ == "__main__":
    main()

