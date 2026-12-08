"""Score the fixed construction audit with explicit engineering ratings."""
from collections import Counter

from prepare_construction_quality import OUT
from prepare_formal_evaluation import read, save, sha, write_jsonl
from run_formal_evaluation import read_lines

FIELDS = ("metric", "row_role", "column_role", "period", "unit", "scope")


def main():
    extraction = ("observation_evidence.jsonl", "table_text_evidence.jsonl")
    review = read(OUT / "review_decisions.json")
    if review["evidence_sha256"] != {name: sha(OUT / name) for name in extraction}:
        raise ValueError("Reviewed evidence changed")
    obs, links = [read_lines(OUT / file) for file in extraction]
    field_counts = {f: Counter() for f in FIELDS}
    by_table = {}
    for row in obs:
        table = row["table"]
        cell = row["cell"]
        ratings = review["observation_exceptions"].get(table, {}).get(cell, {})
        row["ratings"] = {}
        counts = by_table.setdefault(table, {f: Counter() for f in FIELDS})
        for field in FIELDS:
            if row["expected"][field] is None:
                status, reason = "not_applicable", "Source review did not require a scope for this observation."
            elif not row["available"]:
                status, reason = "missing", "Observation not available in graph."
            else:
                status, reason = ratings.get(field, ["correct", "Source checked."])
            if field == "unit" and status == "correct" and not all(row["unit_check"].values()):
                raise ValueError(f"Unreviewed unit discrepancy: {table} {cell}")
            row["ratings"][field] = {"status": status, "reason": reason}
            field_counts[field][status] += 1
            counts[field][status] += 1
    for row in links:
        key = ":".join(row[k] for k in ("table", "cell", "paragraph"))
        status, reason = review["link_ratings"][key]
        row["rating"] = {"status": status, "reason": reason}
    write_jsonl(OUT / "observation_audit.jsonl", obs)
    write_jsonl(OUT / "table_text_audit.jsonl", links)

    def summary(counter):
        return {k: counter[k] for k in ("correct", "partial", "wrong", "missing", "not_applicable")}

    report = {"manifest_sha256": sha(OUT / "manifest.json"), "review_sha256": sha(OUT / "review_decisions.json"),
              "tables": len(by_table), "observations": len(obs), "built": sum(row["available"] for row in obs),
              "numeric_values_match": sum(row.get("unit_check", {}).get("normalized_value", False) for row in obs),
              "numeric_source_evidence_match": sum(row.get("backed_by_raw_cell", False) for row in obs),
              "fields": {f: summary(c) for f, c in field_counts.items()},
              "tables_by_field": {tag: {f: summary(c) for f, c in fields.items()} for tag, fields in by_table.items()},
              "table_text": {"checks": len(links), "ratings": dict(Counter(row["rating"]["status"] for row in links)),
                             "same_scope_amount_links": sum(row["label"] in {"exact_amount", "rounded_amount"} for row in links),
                             "same_scope_amount_links_fully_supported": sum(row["label"] in {"exact_amount", "rounded_amount"}
                                                                           and row["rating"]["status"] == "correct" for row in links)}}
    save(OUT / "report.json", report)
    print(report["fields"], report["table_text"], flush=True)


if __name__ == "__main__":
    main()

