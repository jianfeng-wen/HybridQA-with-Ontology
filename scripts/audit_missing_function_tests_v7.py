"""Trace why retained functions have no current-graph replay fixture."""
from argparse import ArgumentParser
from pathlib import Path
import json

from fibo_hybridqa import sequential_schema_v4 as s


DEFAULT = (
    Path(__file__).resolve().parents[1]
    / "outputs/hybridqa_football_35_15_v6/train"
)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def arguments(record):
    if record.get("arguments") is not None:
        return record["arguments"]
    return (record.get("parameter_extraction") or {}).get("arguments")


def inspect(training):
    training = Path(training)
    functions = read(training / "functions_final.json")
    probes = read(training / "probes.json")
    tests = []
    for path in sorted(training.glob("questions/*/**/function_tests.json")):
        for record in read(path).get("tests", []):
            tests.append({"file": str(path.relative_to(training)), **record})
    expected = {function["id"]: s.digest(function) for function in functions}
    rows = {}
    for function in functions:
        function_id = function["id"]
        candidates = [
            {"source": "tests", **record}
            for record in tests
            if record.get("function_id") == function_id
        ]
        candidates += [
            {"source": "probes", **record}
            for record in probes
            if record.get("function_id") == function_id
        ]
        exact = [
            row
            for row in candidates
            if row.get("definition_sha256") == expected[function_id]
            and arguments(row) is not None
            and row.get("status") in (None, "passed")
        ]
        rows[function_id] = {
            "definition_sha256": expected[function_id],
            "candidate_count": len(candidates),
            "exact_bound_success_count": len(exact),
            "exact_bound_successes": [
                {
                    "source": row["source"],
                    "file": row.get("file"),
                    "question_id": row.get("question_id"),
                    "arguments": arguments(row),
                    "value": (row.get("result") or {}).get("value", row.get("value")),
                    "has_graph": bool(row.get("graph")),
                }
                for row in exact
            ],
            "candidate_receipts": [
                {
                    "source": row["source"],
                    "file": row.get("file"),
                    "question_id": row.get("question_id"),
                    "definition_sha256": row.get("definition_sha256"),
                    "definition_matches": row.get("definition_sha256")
                    == expected[function_id],
                    "status": row.get("status"),
                    "arguments": arguments(row),
                    "error": (row.get("error") or "")[:500],
                    "has_graph": bool(row.get("graph")),
                }
                for row in candidates
            ],
        }
    return {
        "version": "missing-function-test-audit-v7",
        "training": str(training),
        "rows": rows,
    }


def main():
    parser = ArgumentParser()
    parser.add_argument("--training", type=Path, default=DEFAULT)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--function-id", action="append", default=[])
    args = parser.parse_args()
    report = inspect(args.training)
    if args.function_id:
        report["rows"] = {
            key: value
            for key, value in report["rows"].items()
            if key in set(args.function_id)
        }
    output = args.output or args.training.parent / "v7_missing_function_tests.json"
    s.save(output, report)
    print(json.dumps({"output": str(output), "functions": len(report["rows"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
