"""Prepare locally unseen revenue and negative-control reports."""
from prepare_formal_evaluation import ROOT, TEST, adapt_context, paths, read, save, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/amount_links"
NEW = {"8cf370ca-9d1b-49fb-9452-cdb121733954": "quarterly_revenue",
       "7650d42c0b8ee9e5720698566b70419b": "quarterly_costs",
       "596a9a79bc3d68a5fedca7987319a5f9": "revenue_changes"}

if __name__ == "__main__":
    sources = [adapt_context(row, split)[0] for split, path in (("test_gold", TEST), ("train", paths()[1]))
               for row in read(path) if row["table"]["uid"] in NEW]
    if len(sources) != len(NEW):
        raise ValueError("Additional validation contexts are incomplete")
    OUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    construct(OUT)

