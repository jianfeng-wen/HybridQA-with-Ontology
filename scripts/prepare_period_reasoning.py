"""Prepare fresh source-only reports for validation of period reasoning."""
from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.candidate.comparison_period_runtime import ComparisonPeriodRuntime
from prepare_formal_evaluation import ENV, ROOT, TEST, adapt_context, digest, paths, read, sha, write_jsonl
from prepare_integrated_revision import construct
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/period_reasoning"
CONFIG = ROOT / "configs/period_reasoning_validation.json"
RELEASE = ROOT / "outputs/parser_coverage_revision/release.json"


def prepare(output=OUT, config=CONFIG):
    output.mkdir(exist_ok=True)
    tables = read(config)["tables"]
    runtime = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))
    used = {r["context_id"].split(":")[1] for file in (ROOT / "outputs").rglob("sources.jsonl")
            if output not in file.parents for r in read_lines(file)}
    used |= {read(file)["context_id"].split(":")[1] for file in (ROOT / "outputs").rglob("interpretation.json")
             if output not in file.parents}
    raw = {r["table"]["uid"]: r for r in read(TEST)}
    duplicate = {digest(r["table"]["table"]) for file in paths() for r in read(file)}
    duplicate |= {digest(raw[uid]["table"]["table"]) for uid in used if uid in raw}
    sources = []
    for table in tables:
        uid = table["uid"]
        key = digest(raw[uid]["table"]["table"])
        if uid in used or key in duplicate:
            raise ValueError(f"Non-fresh table: {uid}")
        duplicate.add(key)
        source, _, _ = adapt_context(raw[uid], "test_gold")
        sources.append(source)
    manifest = output / "manifest.json"
    prior_count = read(manifest)["prior_contexts_checked"] if manifest.exists() else len(used)
    freeze(manifest, {"config_sha256": sha(config), "dataset_sha256": sha(TEST),
                                   "release_id": runtime.release_id, "sources_digest": digest(sources),
                                   "prior_contexts_checked": prior_count})
    write_jsonl(output / "sources.jsonl", sources)
    freeze(output / "source_profile.json", {"development": [s["context_id"] for s in sources]})
    if not (output / "interpretation/summary.json").exists():
        construct(output)
    graphs = {}
    for row in read(output / "interpretation/summary.json")["results"]:
        if row["status"] == "success":
            record = read(output / "interpretation" / row["file"])
            _, graph, _ = runtime.build_views(record)
            graphs[row["context_id"]] = graph
    freeze(output / "graphs.json", graphs)


if __name__ == "__main__":
    prepare()
