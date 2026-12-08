"""Validate saved pilot artifacts and run the existing local task reasoner."""
import argparse
import json
from decimal import Decimal
from pathlib import Path
import sys

from rdflib import Graph, Namespace, RDF
from rdflib.compare import isomorphic

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_schema_pilot import reason
from fibo_hybridqa.sales_pilot import read, save, verify_queries

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/sales_pilot")
    args = parser.parse_args()
    output = args.output
    profile = read(ROOT / "configs/sales_pilot.json")
    ns = Namespace(profile["namespace"])
    observations = read(output / "observations.json")
    graph = Graph().parse(output / "graph.ttl")
    records = [json.loads(s) for s in (ROOT / "outputs/schema_hybrid_pilot/reviewed_contexts.jsonl").read_text(encoding="utf-8").splitlines()]
    source = next(r["source"] for r in records if r["context_id"] == profile["context_id"])
    locations = {c["id"]:c["raw_text"] for c in source["table"]["cells"]}
    locations.update({p["id"]:p["text"] for p in source["paragraphs"]})
    checks = {
        "observation_count":len(observations) == 28 == len(set(graph.subjects(RDF.type, ns.Observation))),
        "unique_ids":len({o["id"] for o in observations}) == 28,
        "decimal_scaling":all(Decimal(o["reported_number"]) * Decimal(o["normalization_factor"]) == Decimal(o["normalized_value"]) for o in observations),
        "evidence_exact":all(e["quote"] == locations[e["source_id"]] for o in observations for e in o["evidence"]),
        "currency_unresolved":all(o["currency"] is None for o in observations),
        "same_rdf_in_both_formats":isomorphic(graph, Graph().parse(output / "graph.owl"))
    }
    queries = verify_queries(graph, ns)
    save(output / "query_checks.json", queries)
    result = {"artifact_checks":checks, "query_checks_passed":sum(q["passed"] for q in queries),
              "query_checks_total":len(queries), "local_task_reasoner":reason(output / "graph.owl"),
              "scope":"Source-pinned engineering pilot; external ontology references are annotations. Full FIBO union and held-out QA are outside this validation."}
    save(output / "validation_report.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not all(checks.values()) or not all(q["passed"] for q in queries) or result["local_task_reasoner"]["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()

