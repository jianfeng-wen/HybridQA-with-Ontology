"""Zero-model replay of the retained catalog against saved training graphs."""
from argparse import ArgumentParser
from pathlib import Path
import json

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_registry_v7 import (
    latest_successful_receipts,
    verify_catalog_on_graph,
)


DEFAULT = (
    Path(__file__).resolve().parents[1]
    / "outputs/hybridqa_football_35_15_v6/train"
)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def probe(training, extra_probes=None):
    training = Path(training)
    schema = read(training / "schema_final.json")
    functions = read(training / "functions_final.json")
    probes = read(training / "probes.json")
    for path in extra_probes or []:
        value = read(path)
        probes.extend(value.get("probes", value))
    rounds = []
    for path in sorted(training.glob("questions/*/graph_adopted.json")):
        graph = read(path)
        report = verify_catalog_on_graph(
            functions, schema, graph, tests=[], history=probes
        )
        rounds.append(
            {
                "file": str(path.relative_to(training)),
                "context_id": graph.get("context_id"),
                "available": len(report["available_function_ids"]),
                "unavailable": len(report["unavailable_function_ids"]),
                "receipts": report["receipts"],
            }
        )
    latest = latest_successful_receipts(rounds)
    final_missing = [
        function["id"]
        for function in functions
        if function["id"] not in latest
        or latest[function["id"]]["definition_sha256"] != s.digest(function)
    ]
    return {
        "version": "function-registry-probe-v7",
        "training": str(training),
        "rounds_checked": len(rounds),
        "function_count": len(functions),
        "latest_successful_receipts": len(latest),
        "missing_final_function_ids": final_missing,
        "rounds": rounds,
        "uses_model": False,
        "uses_gold": False,
    }


def main():
    parser = ArgumentParser()
    parser.add_argument("--training", type=Path, default=DEFAULT)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Defaults to a new file beside the training directory.",
    )
    parser.add_argument("--extra-probes", type=Path, action="append", default=[])
    args = parser.parse_args()
    output = args.output or args.training.parent / "v7_function_registry_probe.json"
    report = probe(args.training, args.extra_probes)
    s.save(output, report)
    print(
        json.dumps(
            {
                "output": str(output),
                "rounds_checked": report["rounds_checked"],
                "function_count": report["function_count"],
                "latest_successful_receipts": report[
                    "latest_successful_receipts"
                ],
                "missing_final_function_ids": report[
                    "missing_final_function_ids"
                ],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
