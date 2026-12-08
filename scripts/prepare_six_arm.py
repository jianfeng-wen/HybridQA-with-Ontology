"""Lock and prepare the original reports for the 35/15 experiment."""
import argparse
from collections import defaultdict
from pathlib import Path
import random
import re

from run_feedback_pipeline import require
from run_pipeline import ROOT, digest, interpret_sample, load_datasets, prepare_sample, read, save, sha

CONFIG = ROOT / "configs/six_arm_35_15.json"
PARENT = "outputs/metric_scope_release/release.json"


def eligible(record):
    return 3 <= len(record["table"]["table"]) <= 18 and sum(
        len(p["text"]) for p in record["paragraphs"]) <= 6500


def select():
    _, data = load_datasets([{"split": "train"}, {"split": "test_gold"}])
    rng = random.Random(20261128)
    training = read(ROOT / "configs/feedback_pipeline.json")["train"]
    used = {s["uid"] for s in training}
    hashes = {digest(data["train"][uid]["table"]["table"]) for uid in used}
    pool = list(data["train"].values())
    rng.shuffle(pool)
    count = sum(len(s["questions"]) for s in training)
    for raw in pool:
        uid = raw["table"]["uid"]
        digest_ = digest(raw["table"]["table"])
        if uid in used or digest_ in hashes or not eligible(raw):
            continue
        valid = [q for q in raw["questions"] if q["answer_type"] in {"arithmetic", "span", "multi-span"}
                 and q.get("answer") is not None]
        if len(valid) < 4:
            continue
        sample = valid[:min(4, 35-count)]
        training.append({"split": "train", "uid": uid, "questions": [
            {"id": f"build_{q['uid']}", "order": q["order"], "evidence": []} for q in sample]})
        count += len(sample)
        used.add(uid)
        hashes.add(digest_)
        if count == 35:
            break
    special = "06f4135ecdf57596ac473ab26bbe4b21"
    total = [{"split": "test_gold", "uid": special, "questions": [
        {"id": "ebitda_definition", "order": 3, "evidence": ["p2"], "stratum": "text"}]}]
    used.add(special)
    hashes.add(digest(data["test_gold"][special]["table"]["table"]))
    banned = set()
    for file in ("narrative_holdout.json", "monetary_real_evaluation.json", "iterative_refinement_holdout.json"):
        banned.update(s["uid"] for s in read(ROOT / "configs" / file)["inference"])
    pool = list(data["test_gold"].values())
    rng.shuffle(pool)
    quotas = {"table_arithmetic": 5, "hybrid_arithmetic": 3, "hybrid_span": 3, "text": 3}
    selected = defaultdict(int)
    for raw in pool:
        uid = raw["table"]["uid"]
        digest_ = digest(raw["table"]["table"])
        if uid in used or uid in banned or digest_ in hashes or not eligible(raw):
            continue
        for q in raw["questions"]:
            origin, kind = q["answer_from"], q["answer_type"]
            group = {("table", "arithmetic"): "table_arithmetic",
                    ("table-text", "arithmetic"): "hybrid_arithmetic", ("table-text", "span"): "hybrid_span",
                    ("text", "span"): "text"}.get((origin, kind))
            if group is None or selected[group] >= quotas[group] or q.get("answer") is None:
                continue
            total.append({"split": "test_gold", "uid": uid, "questions": [
                {"id": f"test_{q['uid']}", "order": q["order"], "evidence": [], "stratum": group}]})
            selected[group] += 1
            used.add(uid)
            hashes.add(digest_)
            break
        if len(total) == 15:
            break
    require(count == 35 and len(total) == 15, "Sample quotas not met")
    return {"seed": 20261128, "parent_release": PARENT, "task": read(ROOT / "configs/feedback_pipeline.json")["task"],
            "train": training, "inference": total,
            "typing_config": "configs/fibo_ebitda_typing.json"}


def prepare(config_path, output):
    from concurrent.futures import ThreadPoolExecutor
    if not config_path.exists():
        save(config_path, select())
    config = read(config_path)
    paths, data = load_datasets(config["train"] + config["inference"])
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"config_sha256": sha(config_path), "dataset_sha256": {k: sha(v) for k,v in paths.items()}}
    save(output / "inputs.json", manifest)

    def phase(key):
        specs = config[key]
        sources, questions, _ = prepare_sample(specs, data)
        out = output / key
        records = interpret_sample(out, sources, questions)
        save(out / "records.json", records)
        return key, len(sources), len(questions)

    with ThreadPoolExecutor(max_workers=2) as executor:
        for item in executor.map(phase, ("train", "inference")):
            print(item, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=CONFIG)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    prepare(args.config.resolve(), args.output.resolve())
