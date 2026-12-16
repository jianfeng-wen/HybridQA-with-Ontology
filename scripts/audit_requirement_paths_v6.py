"""Compile training requirements into graph probes without modifying the historical pipeline."""

import argparse
from collections import Counter
from pathlib import Path

from study_header_cells_v6 import load_rounds
from study_linkml_v6 import read, write

from fibo_hybridqa.dependency_replay_v6 import explicit_graph
from fibo_hybridqa.requirement_paths_v6 import check_paths, reverse_questions
from fibo_hybridqa.sequential_schema_v4 import digest


def run(train, output):
    rounds = load_rounds(train, output)
    states = Counter()
    matrix = Counter()
    required = Counter()
    for i, (_, source) in rounds.items():
        root = train / "questions" / f"{i:03d}"
        req = read(root / "requirements.json")
        checks = read(root / "requirement_coverage_adopted.json")["checks"]
        schema = read(root / "schema_adopted.json")
        graph = read(root / "graph_adopted.json")
        if (
            graph["schema_sha256"] != digest(schema)
            or graph["context_id"] != source["context_id"]
            or req["context_id"] != source["context_id"]
        ):
            raise ValueError("Input alignment failed")
        trace = check_paths(source, schema, explicit_graph(graph), req["requirements"], checks)
        required.update(c["status"] for c in checks if c["required"])
        states.update(r["state"] for r in trace)
        matrix.update(r["old"] + " -> " + r["state"] for r in trace)
        probes = reverse_questions(schema)
        used = sorted({p for r in trace for p in r["predicates"]})
        write(
            output / f"{i:03d}.json",
            {
                "schema": digest(schema),
                "source": source["context_id"],
                "trace": trace,
                "queries": [probes[p] for p in used],
            },
        )
    result = {"required": required, "paths": states, "comparison": matrix}
    write(output / "summary.json", result)
    print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output)
