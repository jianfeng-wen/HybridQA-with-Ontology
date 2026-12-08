"""Prepare source-only comparison-column checks from previously unused reports."""
from prepare_formal_evaluation import ROOT, TEST, adapt_context, read, save, write_jsonl
from prepare_integrated_revision import construct

OUT = ROOT / "outputs/comparison_periods"
NEW = {"4b4d7f4fdc70ff44fecb6b6844cdb1bd": "explicit_service_variance",
       "2da56df966a1c15057d2661ce589be1c": "affiliate_variance",
       "d80ea6ee60a1b1f11e971791784d7d6c": "unoriented_change",
       "6ba2031f27ef9758e452677e8396e806": "actual_and_constant_currency"}

if __name__ == "__main__":
    sources = [adapt_context(r, "test_gold")[0] for r in read(TEST) if r["table"]["uid"] in NEW]
    if len(sources) != len(NEW):
        raise ValueError("Missing comparison validation contexts")
    OUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT / "sources.jsonl", sources)
    save(OUT / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    construct(OUT)

