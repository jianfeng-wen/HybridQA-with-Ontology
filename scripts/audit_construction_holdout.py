"""Export comparable graph evidence under a locked construction benchmark."""
from decimal import Decimal

from dotenv import dotenv_values

from fibo_hybridqa.candidate.comparison_period_runtime import ComparisonPeriodRuntime
from fibo_hybridqa.table_interpretation import compact, number
from prepare_construction_holdout import OUT
from prepare_formal_evaluation import ENV, RELEASE, ROOT, TEST, read, save, sha, write_jsonl


def unit_checks(row, unit, target, raw):
    factor = Decimal("0.01") if target["kind"] == "percent" else Decimal(target["scale"])
    return {"kind": unit["unit_kind"] == target["kind"], "scale": unit["scale"] == target["scale"],
            "currency": row["currency"] == target["currency"],
            "value": row["normalized_value"] is not None and Decimal(row["normalized_value"]) == number(raw) * factor}


def capture(graph, expected, loc):
    entry = next((r for r in graph["observations"] if r["cell_id"] == expected["cell"]), None)
    if entry is None:
        return {"available": False}
    dims = {r["id"]: r for r in graph["dimensions"]}
    roles = {r["id"]: r for r in graph.get("column_roles", [])}
    by_axis = {key: [dims[id_] for id_ in values] for key, values in entry["bindings"].items() if values}
    return {"available": True, "dimensions": by_axis, "normalized": entry["normalized_value"],
            "unit_check": unit_checks(entry, by_axis["unit"][0], expected["unit"], loc[expected["cell"]]["text"]),
            "comparison_periods": entry.get("comparison_periods"), "column_role": roles.get(entry.get("column_role_id")),
            "links": entry["text_links"]}


def _triggers(audit):
    result = {}
    for key, rows in {
        "monetary_scale": [x for x in audit["unit_events"] if x["status"] == "recovered"],
        "comparison_period": [x for x in audit["comparison_period_events"] if x["status"] == "verified"],
        "source_scope": audit["scope_events"],
        "structured_column_role": audit["column_roles"]["bindings"],
        "amount_link": [x for x in audit["amount_link_events"] if x["kind"] in {"direct_exact", "direct_rounded"}],
    }.items():
        result[key] = rows
    return result


def extract():
    locked = read(OUT / "manifest.json")
    checks = {TEST: locked["dataset_sha256"], OUT / "annotations.json": locked["annotations_sha256"],
              OUT / "sources.jsonl": locked["sources_sha256"]}
    checks.update({ROOT / p: v for p, v in locked["code_sha256"].items()})
    if any(sha(p) != expected for p, expected in checks.items()):
        raise ValueError("Frozen evaluation input or implementation changed")
    reference = read(OUT / "annotations.json")
    runtime = ComparisonPeriodRuntime(RELEASE, dotenv_values(ENV))
    if runtime.release_id != locked["release_id"]:
        raise ValueError("Frozen base release changed")
    interpretations = {row["context_id"]: row for row in read(OUT / "interpretation/summary.json")["results"]}
    matrix, cases, tables = [], [], []
    for table in reference["tables"]:
        tag = table["tag"]
        context = "test_gold:" + table["uid"]
        item = interpretations[context]
        if item["status"] != "success":
            tables.append({"table": tag, "status": item["status"], "construction_failure": item})
            for line in table["cells"]:
                matrix.append({"table": tag, "cell": line["cell"], "expected": line,
                               "baseline": {"available": False}, "candidate": {"available": False}})
            for opportunity in reference["opportunities"]:
                if opportunity["table"] == tag:
                    cases.append({**opportunity, "triggered": False, "matches": [], "pending": None,
                                  "construction_available": False})
            continue
        record = read(OUT / "interpretation" / item["file"])
        baseline, candidate, audit = runtime.build_views(record)
        loc, _ = compact(record["source"])
        triggers = _triggers(audit)
        target = OUT / "graphs" / f"{tag}.json"
        target.parent.mkdir(exist_ok=True)
        save(target, {"baseline": baseline, "candidate": candidate, "audit": audit})
        tables.append({"table": tag, "status": "success", "interpretation_sha256": sha(OUT / "interpretation" / item["file"]),
                       "observations": {"baseline": len(baseline["observations"]), "candidate": len(candidate["observations"])},
                       "rule_trigger_counts": {key: len(values) for key, values in triggers.items()}})
        for expected in table["cells"]:
            row = {"table": tag, "cell": expected["cell"], "expected": expected, "raw": loc[expected["cell"]],
                   "baseline": capture(baseline, expected, loc), "candidate": capture(candidate, expected, loc)}
            matrix.append(row)
        for opportunity in reference["opportunities"]:
            if opportunity["table"] != tag:
                continue
            cell, paragraph = opportunity["cell"], opportunity["paragraph"]
            values = triggers[opportunity["rule"]]
            matches = [e for e in values if e.get("cell_id", e.get("cell")) == cell
                       and (not paragraph or e.get("paragraph") == paragraph)]
            pending = next((e for e in audit["comparison_period_events"]
                            if opportunity["rule"] == "comparison_period" and e["cell_id"] == cell and e["status"] == "unresolved"), None)
            cases.append({**opportunity, "triggered": bool(matches), "matches": matches, "pending": pending,
                          "construction_available": True})
    write_jsonl(OUT / "field_evidence.jsonl", matrix)
    write_jsonl(OUT / "rule_evidence.jsonl", cases)
    save(OUT / "construction.json", tables)
    for r in matrix:
        base, after = r["baseline"], r["candidate"]
        dims = {k: [(d["label"], [e["source"] for e in d["evidence"]]) for d in group]
                for k, group in after.get("dimensions", {}).items()}
        print(r["table"], r["cell"], base["available"], after["available"], after.get("unit_check"), dims)
    for r in cases:
        print("rule", r["rule"], r["table"], r["cell"], r["expected"], r["triggered"],
              (r.get("pending") or {}).get("reason"), [(x.get("kind"), x.get("reason")) for x in r["matches"]])


if __name__ == "__main__":
    extract()

