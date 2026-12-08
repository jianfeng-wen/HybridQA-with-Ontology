"""Prepare untouched reports for scope guard checks."""
from prepare_formal_evaluation import ROOT, TEST, adapt_context, read, save, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/scope_revision"
NEW = {"3221ab99f4eec6b8d95137c48051aa5a": "segment_operating_income",
       "24e23b5428ac97c8ae3cca76f5382437": "recast_quarters",
       "a8c11cade3237853c6a6869143f7ec37": "retail_scope_restatement"}

if __name__ == "__main__":
    sources = [adapt_context(row, "test_gold")[0] for row in read(TEST) if row["table"]["uid"] in NEW]
    if len(sources) != len(NEW):
        raise ValueError("New contexts are incomplete")
    OUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    construct(OUT)

