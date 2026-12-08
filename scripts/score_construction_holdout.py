"""Aggregate frozen holdout evidence and explicit engineering review decisions."""
from collections import Counter, defaultdict

from prepare_construction_holdout import OUT
from prepare_formal_evaluation import read, save, sha, write_jsonl
from run_formal_evaluation import read_lines

FIELDS = ("metric", "row", "column", "period", "unit", "scope")
ARMS = ("baseline", "candidate")


def main():
    review = read(OUT / "review_decisions.json")
    if review["evidence_sha256"] != {f: sha(OUT / f) for f in ("field_evidence.jsonl", "rule_evidence.jsonl")}:
        raise ValueError("Reviewed evidence changed")
    evidence = read_lines(OUT / "field_evidence.jsonl")
    rule_cases = read_lines(OUT / "rule_evidence.jsonl")
    sample = {r["tag"]: r for r in read(OUT / "manifest.json")["sample"]}
    matrix = []
    for row in evidence:
        tag, cell = row["table"], row["cell"]
        ratings = {}
        for arm in ARMS:
            old = review["shared"].get(tag, {}).get(cell, {})
            specific = review.get(arm, {}).get(tag, {}).get(cell, {})
            outcome = {}
            for field in FIELDS:
                default = ["correct", "Source checked."] if row[arm]["available"] else ["missing", "Observation not built."]
                decision = {**old, **specific}.get(field, default)
                if not row[arm]["available"] and decision[0] != "not_applicable":
                    decision = default
                if field == "unit" and decision[0] == "correct" and not all(row[arm]["unit_check"].values()):
                    raise ValueError(f"Unreviewed unit mismatch: {tag} {cell}")
                outcome[field] = {"status": decision[0], "reason": decision[1]}
            ratings[arm] = outcome
        matrix.append({**row, "identity": sample[tag]["identity"], "ratings": ratings})
    write_jsonl(OUT / "field_audit.jsonl", matrix)

    by_key = {(row["table"], row["cell"]): row for row in matrix}
    failures = []
    for row in matrix:
        for field, value in row["ratings"]["candidate"].items():
            if value["status"] in {"partial", "wrong", "missing"}:
                failures.append({"table": row["table"], "cell": row["cell"], "check": field, **value})

    groups = defaultdict(list)
    for case in rule_cases:
        rule, table, cell = (case[k] for k in ("rule", "table", "cell"))
        key = ":".join((rule, table, cell))
        row = by_key[table, cell]
        check = None
        if case["triggered"]:
            if rule == "monetary_scale":
                check = all(row["candidate"]["unit_check"].values())
            elif rule == "comparison_period":
                value = row["candidate"]["comparison_periods"]
                years = f'{value["comparison"]["year"]} vs {value["base"]["year"]}'
                check = years == row["expected"]["period"] and value["value_reconciled"]
            else:
                raise ValueError(f"Unreviewed rule trigger: {key}")
        missed = review["no_trigger"].get(key) if case["expected"] and not case["triggered"] else None
        if case["expected"] and not case["triggered"] and not missed:
            raise ValueError(f"Unreviewed missed opportunity: {key}")
        if missed and not missed.startswith("already_represented:"):
            failures.append({"table": table, "cell": cell, "check": rule,
                             "status": "no_trigger", "reason": missed})
        groups[rule].append({**case, "valid_trigger": check, "no_trigger_note": missed})
    write_jsonl(OUT / "rule_audit.jsonl", [item for values in groups.values() for item in values])
    for item in review["links"]:
        if item["candidate"] == "wrong":
            failures.append({"table": item["table"], "cell": item["cell"],
                             "paragraph": item["paragraph"], "check": "table_text_link",
                             "status": "wrong", "reason": item["reason"]})
    write_jsonl(OUT / "failure_queue.jsonl", failures)
    write_jsonl(OUT / "table_text_audit.jsonl", review["links"])

    def summarise(rows):
        return {arm: {"observations_built": sum(r[arm]["available"] for r in rows),
                      "numeric_values_verified": sum(bool(r[arm].get("unit_check", {}).get("value")) for r in rows),
                      "fields": {f: dict(Counter(r["ratings"][arm][f]["status"] for r in rows)) for f in FIELDS}}
                for arm in ARMS}

    construction = read(OUT / "construction.json")
    report = {"manifest_sha256": sha(OUT / "manifest.json"),
              "review_sha256": sha(OUT / "review_decisions.json"),
              "sample": {"tables": len(sample), "unique_header_signatures": len({x["header_signature"] for x in sample.values()}),
                         "identity_modes": dict(Counter(r["identity"] for r in sample.values())), "observations": len(matrix)},
              "fields": summarise(matrix),
              "explicit_issuer_subset": summarise([r for r in matrix if r["identity"] == "explicit"]),
              "full_graph_observations": {arm: sum(r["observations"][arm] for r in construction) for arm in ARMS},
              "rules": {name: {"opportunities": len(values), "expected_positive": sum(r["expected"] for r in values),
                               "triggered": sum(r["triggered"] for r in values),
                               "appropriate_triggers": sum(r["triggered"] and r["expected"] and r["valid_trigger"] for r in values),
                               "misbindings": sum(r["triggered"] and (not r["expected"] or not r["valid_trigger"]) for r in values),
                               "missed_positive": sum(r["expected"] and not r["triggered"] for r in values),
                               "already_represented": sum((r["no_trigger_note"] or "").startswith("already_represented:") for r in values),
                               "coverage_gaps": sum((r["no_trigger_note"] or "").startswith("coverage_gap:") for r in values)}
                        for name, values in groups.items()},
              "table_text_links": {arm: dict(Counter(r[arm] for r in review["links"])) for arm in ARMS},
              "failures": dict(Counter(item["status"] for item in failures))}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

