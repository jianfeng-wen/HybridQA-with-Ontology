"""Replay source scope changes against the prior audit and three unseen reports."""
from collections import Counter
from decimal import Decimal

from dotenv import dotenv_values

from fibo_hybridqa.candidate.scope_runtime import ScopeRuntime
from prepare_construction_quality import OUT as QUALITY
from prepare_formal_evaluation import ENV, RELEASE, read, save, sha, write_jsonl
from prepare_scope_revision import NEW, OUT
from run_formal_evaluation import read_lines


def by_cell(graph):
    return {row["cell_id"]: row for row in graph["observations"]}


def labels(graph, observation, axis):
    names = {d["id"]: d["label"] for d in graph["dimensions"]}
    return [names[k] for k in observation["bindings"][axis]]


def main():
    runtime = ScopeRuntime(RELEASE, dotenv_values(ENV))
    pairs, graph_overview = {}, []
    for directory in (QUALITY, OUT):
        for item in read(directory / "interpretation/summary.json")["results"]:
            if item["status"] != "success":
                graph_overview.append(item)
                continue
            record = read(directory / "interpretation" / item["file"])
            _, prior, _ = super(ScopeRuntime, runtime).build_views(record)
            _, updated, audit = runtime.build_views(record)
            uid = record["context_id"].split(":")[1]
            label = NEW.get(uid) or next(t["tag"] for t in read(QUALITY / "annotations.json")["tables"] if t["uid"] == uid)
            pairs[label] = (prior, updated)
            old, new = by_cell(prior), by_cell(updated)
            if old.keys() != new.keys() or any(old[k][f] != new[k][f] for k in old
                                               for f in ("source_id", "raw_value", "normalized_value", "normalization_factor")):
                raise ValueError("Scope rule changed observations or numeric values")
            entry = {"table": label, "context_id": record["context_id"], "status": "success",
                     "observations": len(new), "events": audit["scope_events"]}
            graph_overview.append(entry)
            folder = OUT / "graphs"
            folder.mkdir(exist_ok=True)
            save(folder / f"{label}.json", updated)

    checks = []
    for tag, label, expectation in [("assets", "old", ["r2", "r3", "r4", "r5"]),
                                    ("segment_operating_income", "new", ["r2", "r3", "r4", "r5"])]:
        old, graph = pairs[tag]
        obs = by_cell(graph)
        ids = {o["id"]: o for o in obs.values()}
        by_total = {ids[x["whole"]]["cell_id"]: x for x in graph.get("scope_rollups", [])}
        for c in (1, 2):
            cell = f"r6c{c}"
            members = [f"{prefix}c{c}" for prefix in expectation]
            record = by_total.get(cell, {})
            role = [ids[i]["cell_id"] for i in record.get("members", [])]
            scope = labels(graph, obs[cell], "scope")
            passes = (role == members and bool(record.get("evidence"))
                      and sum(Decimal(obs[m]["normalized_value"]) for m in members) == Decimal(obs[cell]["normalized_value"])
                      and "All reportable segments including corporate reconciliation" in scope)
            if tag == "assets":
                passes = passes and labels(graph, obs[cell], "category") == ["Consolidated total"]
            checks.append({"table": tag, "cohort": label, "cell": cell, "check": "sum_reconciles_including_corporate",
                           "members": role, "expected_members": members,
                           "baseline_scope": labels(old, by_cell(old)[cell], "scope"), "candidate_scope": scope, "passed": passes})
    old, related = pairs["related"]
    for row in (2, 3, 4):
        for col in (1, 2, 3):
            cell = f"r{row}c{col}"
            obs = by_cell(related)[cell]
            actual = obs.get("scope_qualifiers", [])
            notes = [link["applicability"] for link in obs["text_links"] if link["evidence"]["source"] == "p2"]
            expected = col == 1
            valid = (len(actual) == 1 and actual[0]["covered_entity"] == "FNF" and actual[0]["period_year"] == "2019"
                     and actual[0]["cutoff_date"] == "2019-11-30" and notes == ["subset"]) if expected else (not actual and not notes)
            stable = all(obs["bindings"][k] == by_cell(old)[cell]["bindings"][k] for k in ("period", "scope"))
            checks.append({"table": "related", "cohort": "old", "cell": cell, "check": "counterparty_cutoff",
                           "scope_qualifiers": actual, "p2_applicability": notes, "period_and_scope_preserved": stable,
                           "expected_included": expected, "passed": bool(valid and stable)})
    for tag in ("recast_quarters", "retail_scope_restatement"):
        old, graph = pairs[tag]
        checks.append({"table": tag, "cohort": "new", "check": "unrelated_footnotes_unchanged", "passed": old == graph})

    old_audit = read_lines(QUALITY / "observation_audit.jsonl")
    scope_status = Counter()
    observation_rows = []
    for item in old_audit:
        tag, cell = item["table"], item["cell"]
        before, after = pairs[tag]
        old_row, new_row = by_cell(before)[cell], by_cell(after)[cell]
        old_labels, new_labels = labels(before, old_row, "scope"), labels(after, new_row, "scope")
        grade = item["ratings"]["scope"]["status"]
        expected = item["expected"]["scope"]
        verified = ((expected == "By shipment destination" and new_labels == ["By shipment destination"])
                    or (expected == "All segments including corporate and eliminations"
                        and any(check.get("table") == tag and check.get("cell") == cell and check["passed"] for check in checks)))
        candidate_rating = "correct" if verified else grade
        scope_status[candidate_rating] += 1
        observation_rows.append({"table": tag, "cell": cell, "expected_scope": expected,
                                 "baseline_scope": old_labels, "candidate_scope": new_labels,
                                 "baseline_rating": grade, "candidate_rating": candidate_rating,
                                 "qualifiers": new_row.get("scope_qualifiers", [])})
    write_jsonl(OUT / "observation_replay.jsonl", observation_rows)
    write_jsonl(OUT / "scope_checks.jsonl", checks)
    write_jsonl(OUT / "construction_audit.jsonl", graph_overview)
    report = {"release_id": runtime.release_id, "previous_audit_sha256": sha(QUALITY / "report.json"),
              "unchanged_numeric_observations": sum(row.get("observations", 0) for row in graph_overview),
              "contexts": len(graph_overview), "events": dict(Counter(e["kind"] for x in graph_overview for e in x.get("events", []))),
              "audited_scope": {"observations": len(observation_rows),
                                "baseline": dict(Counter(r["baseline_rating"] for r in observation_rows)),
                                "candidate": dict(scope_status)},
              "guard_checks": {k: {"cases": len(rows), "passed": sum(r["passed"] for r in rows)}
                               for k in ("old", "new") if (rows := [r for r in checks if r["cohort"] == k])}}
    save(OUT / "report.json", report)
    print(report)


if __name__ == "__main__":
    main()

