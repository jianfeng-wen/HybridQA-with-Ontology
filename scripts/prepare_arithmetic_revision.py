"""Prepare a development replay, separate from the frozen test report."""
from collections import Counter

from prepare_formal_evaluation import ENV, RELEASE, ROOT, adapt_context, build, interpret, paths, read, save, sha, write_jsonl

OUT = ROOT / "outputs/arithmetic_revision"
CASES = {
    "15cd82e8-7fe9-4529-a44f-eca0ce5137fb": "annual_revenue",
    "beabd8a7-9ed5-4121-8415-6198bb1d642f": "annual_revenue",
    "7e058249-0f63-4002-912b-598bb9c62352": "snapshot_negative_control",
}
SHARE = "a98c60cd-3990-47d0-9d30-351743be74c7"


def prepare():
    dev = paths()[0]
    selected = []
    sources = []
    OUT.mkdir(parents=True, exist_ok=True)
    for raw in read(dev):
        target = [q for q in raw["questions"] if q["uid"] in CASES
                  or (raw["table"]["uid"] == SHARE and "expressed as a percentage of" in q["question"])]
        if not target and raw["table"]["uid"] != "6aa15859-a841-47eb-ad04-a441599cf05c":
            continue
        source, questions, _ = adapt_context(raw, "dev")
        sources.append(source)
        by_id = {q["source_uid"]: q for q in questions}
        selected.extend({**by_id[q["uid"]], "role": CASES.get(q["uid"], "same_period_share")} for q in target)
    if len(selected) != 4:
        raise ValueError("Inconsistent development replay sample")
    sample = {"split": "dev", "dataset_sha256": sha(dev), "questions": selected}
    if (OUT / "dev_sample.json").exists() and read(OUT / "dev_sample.json") != sample:
        raise ValueError("Development sample changed")
    save(OUT / "dev_sample.json", sample)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [s["context_id"] for s in sources]})
    summary = interpret(OUT / "sources.jsonl", OUT / "source_profile.json", "development", OUT / "interpretation", ENV)
    schema = ROOT / read(RELEASE)["resources"]["schema"]
    build(OUT / "interpretation", schema, OUT / "graphs")
    print(Counter(r["status"] for r in summary["results"]), flush=True)


if __name__ == "__main__":
    prepare()

