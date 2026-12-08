"""Audit direct amount links on locked original examples and source-only additional reports."""
from collections import Counter

from dotenv import dotenv_values

from fibo_hybridqa.candidate.amount_link_runtime import AmountLinkRuntime
from fibo_hybridqa.text_evidence import linked_candidates
from prepare_amount_links import NEW, OUT
from prepare_construction_quality import OUT as QUALITY
from prepare_formal_evaluation import ENV, RELEASE, read, save, sha, write_jsonl
from prepare_scope_revision import OUT as SCOPES

CHECKS = [
    ("revenues", "r7c1", "p2", "rounded"),
    ("revenues", "r8c1", "p3", "exact"),
    ("revenues", "r10c1", "p0", "rounded"),
    ("revenues", "r8c4", "p3", "absent"),
    ("geography", "r3c1", "p1", "subset"),
    ("geography", "r5c1", "p2", "subset"),
    ("related", "r2c1", "p2", "subset"),
    ("related", "r2c2", "p2", "absent"),
    ("quarterly_revenue", "r5c1", "p0", "rounded"),
    ("quarterly_revenue", "r5c2", "p0", "absent"),
    ("quarterly_costs", "r8c1", "p1", "no_verified_revenue"),
    ("revenue_changes", "r2c1", "p1", "no_verified_revenue"),
]


def main():
    runtime = AmountLinkRuntime(RELEASE, dotenv_values(ENV))
    tag_by_id = {item["uid"]: item["tag"] for item in read(QUALITY / "annotations.json")["tables"]}
    graphs, audit = {}, []
    for path in (QUALITY, OUT):
        for item in read(path / "interpretation/summary.json")["results"]:
            tag = ({**tag_by_id, **NEW})[item["context_id"].split(":")[1]]
            if item["status"] != "success":
                audit.append({"table": tag, "status": "construction_unavailable", "construction": item})
                continue
            source = read(path / "interpretation" / item["file"])
            _, baseline, _ = super(AmountLinkRuntime, runtime).build_views(source)
            _, revised, result = runtime.build_views(source)
            old = {x["cell_id"]: x for x in baseline["observations"]}
            new = {x["cell_id"]: x for x in revised["observations"]}
            if (old.keys() != new.keys() or any(old[c][k] != new[c][k] for c in old for k in
                   ("normalized_value", "source_id", "bindings", "currency", "raw_value"))):
                raise ValueError(f"Evidence change altered values or observation scope: {tag}")
            graphs[tag] = (old, new)
            audit.append({"table": tag, "status": "success", "observations": len(new), "events": result["amount_link_events"]})
            target = OUT / "graphs" / f"{tag}.json"
            target.parent.mkdir(exist_ok=True)
            save(target, revised)
    cases = []
    for tag, cell, paragraph, expect in CHECKS:
        base = {"table": tag, "cell": cell, "paragraph": paragraph,
                "cohort": "old" if tag in tag_by_id.values() else "new", "expected": expect}
        if tag not in graphs or cell not in graphs[tag][1]:
            cases.append({**base, "passed": False, "reason": "missing_observation"})
            continue
        old, new = graphs[tag]
        before = [l for l in old[cell]["text_links"] if l["evidence"]["source"] == paragraph]
        after = [l for l in new[cell]["text_links"] if l["evidence"]["source"] == paragraph]
        aligned = [l for l in after if l["applicability"] == "direct" and l.get("amount_alignment")]
        spans = {item["quote"] for item in linked_candidates(new[cell])}
        usable = [l for l in aligned if l["evidence"]["quote"] in spans]
        if expect in {"exact", "rounded"}:
            passed = len(usable) == 1 and usable[0]["amount_alignment"]["match"] == expect
        elif expect == "subset":
            passed = before == after and any(l["applicability"] == "subset" for l in after)
        elif expect == "absent":
            passed = not after
        else:
            passed = not usable and before == after
        cases.append({**base, "before": before, "after": after, "usable_direct_amount": bool(usable), "passed": passed})
    write_jsonl(OUT / "link_checks.jsonl", cases)
    write_jsonl(OUT / "construction_audit.jsonl", audit)
    report = {"release_id": runtime.release_id, "previous_quality_report_sha256": sha(QUALITY / "report.json"),
              "previous_scope_report_sha256": sha(SCOPES / "report.json"),
              "contexts": len(audit), "observation_values_and_bindings_preserved": sum(r.get("observations", 0) for r in audit),
              "events": dict(Counter(e["kind"] for row in audit for e in row.get("events", []))),
              "checks": {cohort: {"count": len(rows), "passed": sum(row["passed"] for row in rows)}
                         for cohort in ("old", "new") if (rows := [x for x in cases if x["cohort"] == cohort])}}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

