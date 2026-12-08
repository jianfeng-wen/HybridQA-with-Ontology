"""Prepare three provisionally unseen development tables for row-anchored comparisons."""
from prepare_formal_evaluation import ROOT, adapt_context, paths, read, save, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/comparison_rows"
UIDS = {"53474060-2736-46cb-bd97-1eb42f0ff3c1", "34f239a7-17d1-4f11-8267-adc13f486668",
        "53eec737-630e-4915-afbb-8c20cdd01263"}


if __name__ == "__main__":
    sources = [adapt_context(raw, "dev")[0] for raw in read(paths()[0]) if raw["table"]["uid"] in UIDS]
    if len(sources) != len(UIDS):
        raise ValueError("Development contexts are incomplete")
    OUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    construct(OUT)

