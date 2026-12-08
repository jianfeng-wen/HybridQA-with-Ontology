"""Pin the parser revision and replay shared interpretations without model calls."""
from decimal import Decimal

from dotenv import dotenv_values

from evaluate_fibo_holdout import OUT as HOLDOUT, freeze
from evaluate_fibo_independent import OUT as INDEPENDENT
from fibo_hybridqa.candidate.comparison_period_runtime import ComparisonPeriodRuntime
from fibo_hybridqa.table_interpretation import build_record
from prepare_formal_evaluation import ENV, RELEASE, ROOT, digest, read, save, sha

OUT = ROOT / "outputs/parser_coverage_revision"
PARSER = "src/fibo_hybridqa/table_interpretation.py"
OLD_LINE = rb'    text = re.sub(r"^[$' + "£€".encode() + rb']\s*(?=\()", "", text)' + b"\n"


def pin_release():
    release = read(RELEASE)
    parser = ROOT / PARSER
    archive = OUT / "legacy_table_interpretation.py"
    fixed = parser.read_bytes()
    if fixed.count(OLD_LINE) != 1:
        raise ValueError("Expected one reviewed accounting change in the parser")
    legacy = fixed.replace(OLD_LINE, b"", 1)
    if not archive.exists():
        archive.write_bytes(legacy)
    if sha(archive) != release["files"][PARSER] or archive.read_bytes() != legacy:
        raise ValueError("Legacy parser does not match the pinned release")
    for path, expected in release["files"].items():
        if path != PARSER and sha(ROOT / path) != expected:
            raise ValueError(f"Unrelated frozen dependency changed: {path}")
    release["version"] += "-accounting-negative"
    release["files"][PARSER] = sha(parser)
    target = OUT / "release.json"
    freeze(target, release)
    return target


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    release = pin_release()
    runtime = ComparisonPeriodRuntime(release, dotenv_values(ENV))
    old = read(INDEPENDENT / "recovery/graphs.json")
    initial = read(INDEPENDENT / "construction.json")["tables"]
    retry = {r["context_id"]: r for r in read(
        INDEPENDENT / "recovery/construction_recovery.json"
    )["retried"] if r["status"] == "success"}
    comparisons = []
    target = None
    for item in initial:
        tag, cid = item["table"], item["context_id"]
        if tag not in old:
            continue
        folder = INDEPENDENT / ("recovery/interpretation" if cid in retry else "interpretation")
        record = read(folder / retry.get(cid, item)["file"])
        _, graph, _ = runtime.build_views(record)
        before = {o["cell_id"]: o for o in old[tag]["observations"]}
        after = {o["cell_id"]: o for o in graph["observations"]}
        comparisons.append({"table": tag, "before": len(before), "after": len(after),
                            "added_cells": sorted(after.keys() - before.keys()),
                            "removed_cells": sorted(before.keys() - after.keys()),
                            "changed_observations": sorted(cell for cell in before.keys() & after.keys()
                                                           if before[cell] != after[cell])})
        if tag == "ebitda":
            cell = "r2c2"
            _, details, _ = build_record(record, runtime.schema)
            issues = [row for row in details["issues"] if row["cell_id"] == cell]
            target = {"cell": cell,
                      "before": read(INDEPENDENT / "recovery/judge_queue.json")["independent_construction_issue"],
                      "after": after[cell], "issues_after": issues}
            save(OUT / "ebitda_graph.json", graph)
    if (not target or Decimal(target["after"]["normalized_value"]) != -50500000
            or any(r["severity"] == "error" for r in target["issues_after"])):
        raise ValueError("Signed amount regression replay failed")
    coverage = {k: read(path)["arms"] for k, path in {
        "observation_only": HOLDOUT / "report.json",
        "with_dimensions": HOLDOUT / "dimension_scoring/report.json",
    }.items()}
    report = {"release_id": runtime.release_id, "release_sha256": sha(release),
              "legacy_release_id": digest(read(RELEASE)), "target": target,
              "construction_replay": comparisons, "coverage_replay": coverage}
    save(OUT / "report.json", report)
    print(comparisons, flush=True)


if __name__ == "__main__":
    main()
