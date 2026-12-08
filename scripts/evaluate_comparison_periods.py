"""Check reported change-column semantics against independently specified coordinates."""
from collections import Counter, defaultdict

from dotenv import dotenv_values

from fibo_hybridqa.candidate.comparison_period_runtime import ComparisonPeriodRuntime
from prepare_comparison_periods import NEW, OUT
from prepare_construction_quality import OUT as QUALITY
from prepare_amount_links import OUT as AMOUNTS
from prepare_formal_evaluation import ENV, RELEASE, read, save, sha, write_jsonl

CHECKS = [
    ("expenses", "r2c1", "ordinary", None),
    ("expenses", "r2c4", "absolute_change", ("2019", "2018")),
    ("expenses", "r2c5", "relative_change", ("2019", "2018")),
    ("expenses", "r6c4", "absolute_change", ("2019", "2018")),
    ("explicit_service_variance", "r3c4", "absolute_change", ("2019", "2018")),
    ("explicit_service_variance", "r3c5", "relative_change", ("2019", "2018")),
    ("affiliate_variance", "r2c3", "absolute_change", ("2018", "2017")),
    ("affiliate_variance", "r3c3", "unresolved", None),
    ("unoriented_change", "r2c1", "unresolved", None),
    ("unoriented_change", "r2c2", "unresolved", None),
    ("actual_and_constant_currency", "r3c2", "relative_change", ("2019", "2018")),
    ("actual_and_constant_currency", "r3c3", "unresolved", None),
]


def evaluate():
    runtime = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))
    annotation = {value["uid"]: value["tag"] for value in read(QUALITY / "annotations.json")["tables"]}
    tables, columns, overview = {}, [], []
    for folder in (QUALITY, OUT):
        for item in read(folder / "interpretation/summary.json")["results"]:
            tag = annotation.get(item["context_id"].split(":")[1]) or NEW[item["context_id"].split(":")[1]]
            if item["status"] != "success":
                overview.append({"table": tag, "construction": item, "status": "construction_unavailable"})
                continue
            record = read(folder / "interpretation" / item["file"])
            _, previous, _ = super(ComparisonPeriodRuntime, runtime).build_views(record)
            _, candidate, audit = runtime.build_views(record)
            old = {o["cell_id"]: o for o in previous["observations"]}
            new = {o["cell_id"]: o for o in candidate["observations"]}
            if old.keys() != new.keys() or any(old[key] != {k: v for k, v in new[key].items() if k != "comparison_periods"} for key in old):
                raise ValueError(f"Period annotations altered pre-existing graph observations: {tag}")
            tables[tag] = (old, new)
            details = audit["comparison_period_events"]
            by_column = defaultdict(list)
            for event in details:
                by_column[event["column"]].append(event)
            for column, changes in sorted(by_column.items()):
                columns.append({"table": tag, "column": column,
                                "status": dict(Counter(e["status"] for e in changes)),
                                "records": changes})
            overview.append({"table": tag, "status": "success", "observations": len(new), "reported_changes": len(details)})
            target = OUT / "graphs" / f"{tag}.json"
            target.parent.mkdir(exist_ok=True)
            save(target, candidate)

    checks = []
    for tag, cell, need, expected in CHECKS:
        pair = tables.get(tag)
        obs = pair[1].get(cell) if pair else None
        actual = obs.get("comparison_periods") if obs else None
        current = [actual[k]["year"] for k in ("comparison", "base")] if actual and actual["status"] == "verified" else None
        if need == "ordinary":
            ok = bool(obs) and actual is None
        elif need == "unresolved":
            ok = bool(actual and actual["status"] == "unresolved" and not current and actual.get("reason"))
        else:
            ok = bool(actual and actual["kind"] == need and tuple(current or []) == expected
                      and actual["evidence"] and actual["value_reconciled"])
        checks.append({"table": tag, "cell": cell, "expected_kind": need, "expected_years": expected,
                       "cohort": "audit" if tag == "expenses" else "new", "actual": actual, "passed": ok})
    write_jsonl(OUT / "column_audit.jsonl", columns)
    write_jsonl(OUT / "checks.jsonl", checks)
    save(OUT / "construction.json", overview)
    rows = [e for item in columns for e in item["records"]]
    report = {"release_id": runtime.release_id, "previous_quality_report_sha256": sha(QUALITY / "report.json"),
              "previous_amount_report_sha256": sha(AMOUNTS / "report.json"),
              "tables": len(overview), "columns": len(columns), "observations_preserved": sum(o.get("observations", 0) for o in overview),
              "row_status": dict(Counter(e["status"] for e in rows)),
              "verification_methods": dict(Counter(e["method"] for e in rows if e.get("method"))),
              "unresolved_reasons": dict(Counter(e["reason"] for e in rows if e.get("reason"))),
              "checks": {name: {"cases": len(subset), "passed": sum(r["passed"] for r in subset)}
                         for name in ("audit", "new") if (subset := [r for r in checks if r["cohort"] == name])}}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    evaluate()

