"""Freeze construction-audit sources before graph generation."""
from prepare_formal_evaluation import ROOT, TEST, adapt_context, digest, paths, read, save, sha, write_jsonl
from prepare_integrated_revision import construct
from run_formal_evaluation import read_lines

OUT = ROOT / "outputs/construction_quality"


def prepare():
    annotations = read(OUT / "annotations.json")
    previous = set()
    for path in (ROOT / "outputs").rglob("sources.jsonl"):
        if OUT not in path.parents and "prepared" not in path.parts:
            previous.update(row["context_id"].split(":")[1] for row in read_lines(path))
    rows = read(TEST)
    index = {row["table"]["uid"]: row for row in rows}
    seen = {digest(row["table"]["table"]) for path in paths() for row in read(path)}
    seen.update(digest(row["table"]["table"]) for row in rows if row["table"]["uid"] in previous)
    sources = []
    for sample in annotations["tables"]:
        uid = sample["uid"]
        raw = index[uid]
        if uid in previous or digest(raw["table"]["table"]) in seen:
            raise ValueError(f"Previously used table: {uid}")
        source, _, _ = adapt_context(raw, "test_gold")
        sources.append(source)
    manifest = {"split": "test_gold", "dataset_sha256": sha(TEST), "annotations_sha256": sha(OUT / "annotations.json"),
                "contexts": [row["context_id"] for row in sources]}
    if (OUT / "manifest.json").exists() and read(OUT / "manifest.json") != manifest:
        raise ValueError("Locked audit annotations or selection changed")
    save(OUT / "manifest.json", manifest)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": manifest["contexts"]})


if __name__ == "__main__":
    prepare()
    construct(OUT)

