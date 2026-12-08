"""Prepare two source-only independent checks for fair-value column binding."""
from prepare_formal_evaluation import ROOT, TEST, adapt_context, paths, read, save, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/fair_value_columns"
SOURCES = {"ee5ecf56-5866-45e3-8fb3-adbb99a9ba3e": ("dev", paths()[0]),
           "eb68753385d270d4b17f5b370691851a": ("test_gold", TEST)}


if __name__ == "__main__":
    sources = []
    for uid, (split, dataset) in SOURCES.items():
        record = next(r for r in read(dataset) if r["table"]["uid"] == uid)
        sources.append(adapt_context(record, split)[0])
    OUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [s["context_id"] for s in sources]})
    construct(OUT)

