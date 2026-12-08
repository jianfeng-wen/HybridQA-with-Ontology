"""Lock a source-reviewed training slice and construct shared v13 observations."""
from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from prepare_formal_evaluation import ENV, ROOT, adapt_context, digest, paths, read, sha, write_jsonl
from prepare_integrated_revision import construct
from prepare_v13_independent import RELEASE
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/scoped_evidence_pilot"
CONFIG = ROOT / "configs/scoped_evidence_pilot.json"
TRAIN = paths()[1]


def prepare():
    OUT.mkdir(exist_ok=True)
    source_by_uid = {r["table"]["uid"]: r for r in read(TRAIN)}
    sources, questions = [], []
    for case_table in read(CONFIG)["train"]:
        source, prompts, _ = adapt_context(source_by_uid[case_table["uid"]], "train")
        by_order = {r["order"]: r["question"] for r in prompts}
        sources.append(source)
        for row in case_table["cases"]:
            # Only the question and context are delivered to the agent.
            questions.append({"id": row["id"], "context_id": source["context_id"],
                              "question": row.get("question") or by_order[row["order"]]})
    manifest = {"config_sha256": sha(CONFIG), "dataset_sha256": sha(TRAIN), "sources_digest": digest(sources),
                "questions_digest": digest(questions), "baseline_release_sha256": sha(RELEASE)}
    freeze(OUT / "manifest.json", manifest)
    if not (OUT / "sources.jsonl").exists():
        write_jsonl(OUT / "sources.jsonl", sources)
        write_jsonl(OUT / "questions.jsonl", questions)
    if (digest(read_lines(OUT / "sources.jsonl")) != manifest["sources_digest"]
            or digest(read_lines(OUT / "questions.jsonl")) != manifest["questions_digest"]):
        raise ValueError("Locked pilot inputs changed")
    freeze(OUT / "source_profile.json", {"development": [s["context_id"] for s in sources]})
    if not (OUT / "interpretation/summary.json").exists():
        construct(OUT)
    runtime = ComponentReActRuntime(RELEASE, dotenv_values(ENV))
    graphs = {}
    for row in read(OUT / "interpretation/summary.json")["results"]:
        if row["status"] == "success":
            record = read(OUT / "interpretation" / row["file"])
            _, graph, _ = runtime.build_views(record)
            graphs[row["context_id"]] = graph
    freeze(OUT / "graphs.json", graphs)


if __name__ == "__main__":
    prepare()
