"""Recover bound execution probes from immutable per-stage training tests."""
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


def question_result(folder):
    path = folder / "result.json"
    return read(path) if path.exists() else {}


def backfill(training):
    training = Path(training)
    functions = {
        function["id"]: function
        for function in read(training / "functions_final.json")
    }
    probes = []
    seen = set()
    for path in sorted(training.glob("questions/*/**/function_tests.json")):
        stage = path.parent
        graph_path = stage / "graph.json"
        if not graph_path.exists():
            continue
        graph = read(graph_path)
        result = question_result(stage.parents[1])
        for record in read(path).get("tests", []):
            function = functions.get(record.get("function_id"))
            bound = arguments(record)
            if (
                function is None
                or record.get("status") != "passed"
                or bound is None
                or record.get("definition_sha256") != s.digest(function)
                or "result" not in record
            ):
                continue
            key = (
                function["id"],
                record["definition_sha256"],
                json.dumps(bound, sort_keys=True, ensure_ascii=False),
            )
            if key in seen:
                continue
            seen.add(key)
            probes.append(
                {
                    "question_id": result.get("question_id"),
                    "function_id": function["id"],
                    "definition_sha256": record["definition_sha256"],
                    "arguments": bound,
                    "value": record["result"].get("value"),
                    "graph": graph,
                    "recovered_from": str(path.relative_to(training)),
                    "acceptance_basis": "passed_bound_test_exact_definition",
                }
            )
    return {
        "version": "function-probe-backfill-v7",
        "training": str(training),
        "probe_count": len(probes),
        "probes": probes,
        "uses_gold": False,
        "meaning": "Recovered immutable stage tests; no execution or score was re-run.",
    }


def main():
    parser = ArgumentParser()
    parser.add_argument("--training", type=Path, default=DEFAULT)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    output = (
        args.output
        or args.training / "probes_backfilled_v7.json"
    )
    report = backfill(args.training)
    s.save(output, report)
    print(
        json.dumps(
            {
                "output": str(output),
                "probe_count": report["probe_count"],
                "function_count": len(
                    {probe["function_id"] for probe in report["probes"]}
                ),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
