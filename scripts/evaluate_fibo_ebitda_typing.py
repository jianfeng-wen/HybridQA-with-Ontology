"""Build one original report and test evidence-bound FIBO class retrieval."""
import argparse
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values
from rdflib import Graph, OWL, RDF, RDFS, SKOS, URIRef

from fibo_hybridqa import fibo_metric_mapping as typing
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from run_feedback_pipeline import formal_graphs, require
from run_pipeline import (ENV, ROOT, adapt_context, digest, interpret_sample, load_datasets, read, save, sha)

CONFIG = ROOT / "configs/fibo_ebitda_typing.json"


def ontology_evidence(path, target):
    model = Graph().parse(path, format="xml")
    term = URIRef(target)
    require((term, RDF.type, OWL.Class) in model, "Target must be a class in the local FIBO RDF")
    labels = sorted(str(item) for item in model.objects(term, RDFS.label))
    definitions = sorted(str(item) for item in model.objects(term, SKOS.definition))
    parents = sorted(str(item) for item in model.objects(term, RDFS.subClassOf) if isinstance(item, URIRef))
    require(labels and definitions and any(p.endswith("/Expression") for p in parents),
            "FIBO class lacks the reviewed expression semantics")
    return {"class_iri": target, "labels": labels, "definitions": definitions, "named_superclasses": parents,
            "module": str(path), "module_sha256": sha(path)}


def matching(rows, cell, expected):
    return len(rows) == 1 and rows[0]["cell"] == cell and Decimal(rows[0]["value"]) == Decimal(expected)


def run(config_path, output):
    require(not output.exists() or not any(output.iterdir()), "Choose an empty run directory")
    config = read(config_path)
    mapping, request = config["mapping"], config["query"]
    release = ROOT / config["release"]
    env = dotenv_values(ENV)
    runtime = ScopedEvidenceRuntime(release, env)
    module = ontology_evidence(Path(config["ontology_module"]), mapping["target_class"])
    spec = config["context"]
    paths, data = load_datasets([spec])
    raw = data[spec["split"]][spec["uid"]]
    source, _, _ = adapt_context(raw, spec["split"])
    output.mkdir(parents=True, exist_ok=True)
    save(output / "manifest.json", {"release_sha256": sha(release), "config_sha256": sha(config_path),
                                   "context_id": source["context_id"], "source_digest": digest(source),
                                   "dataset_sha256": sha(paths[spec["split"]]), "ontology_module_sha256": module["module_sha256"]})
    save(output / "mapping_review.json", {"mapping": mapping, "ontology": module,
                                         "source_proof": typing.proof_for(source, mapping),
                                         "scope": "Use the definition for the unadjusted EBITDA report metric expression."})
    print("Interpret and construct the source graph once", flush=True)
    build = output / "construction"
    sources = {source["context_id"]: source}
    records = interpret_sample(build, sources, [])
    graph = formal_graphs(build, runtime, records, sources)[source["context_id"]]
    off, off_records, _ = typing.project(graph, source, mapping, enabled=False)
    on, on_records, typed = typing.project(graph, source, mapping, enabled=True)
    off.serialize(output / "mapping_off.ttl", format="turtle")
    on.serialize(output / "mapping_on.ttl", format="turtle")
    (output / "class_lookup.rq").write_text(typing.CLASS_QUERY, encoding="utf-8")
    save(output / "mapped_types.json", typed)

    # Read the exported graph back for the same class query in both arms.
    off = Graph().parse(output / "mapping_off.ttl", format="turtle")
    on = Graph().parse(output / "mapping_on.ttl", format="turtle")
    year, target = request["year"], mapping["target_class"]
    before = typing.query(off, off_records, year, class_iri=target)
    after = typing.query(on, on_records, year, class_iri=target)
    local = {label: {"off": typing.query(off, off_records, year, label=label),
                     "on": typing.query(on, on_records, year, label=label)}
             for label in (mapping["source_label"], request["near_miss_label"])}
    proof = typing.proof_for(source, mapping)
    drop = deepcopy(source)
    if proof:
        drop["paragraphs"][int(proof["definition_paragraph"][1:])]["text"] = ""
    no_note, note_records, _ = typing.project(graph, drop, mapping, enabled=True)
    without_evidence = typing.query(no_note, note_records, year, class_iri=target)
    types = list(on.subjects(RDF.type, URIRef(target)))
    added = set(on) - set(off)
    off_locals = local[request["near_miss_label"]]["off"]
    on_locals = local[request["near_miss_label"]]["on"]
    unchanged_local = all(
        [(r["observation_iri"], r["value"]) for r in pair["off"]]
        == [(r["observation_iri"], r["value"]) for r in pair["on"]] for pair in local.values())
    gate = {
        "same_base_graph": set(off) <= set(on) and all(p in {RDF.type, typing.NS.mappingEvidence,
                            typing.NS.sourceLocation, typing.NS.sourceQuote} for _, p, _ in added),
        "class_query_without_mapping_empty": not before,
        "class_query_returns_exact_value": matching(after, request["expected_cell"], request["expected_amount"]),
        "mapping_types_one_metric_expression": len(types) == len(typed) == 1
            and (types[0], RDF.type, typing.NS.MetricExpression) in on,
        "negative_still_present_but_not_typed": matching(off_locals, request["near_miss_cell"], request["near_miss_amount"])
            and matching(on_locals, request["near_miss_cell"], request["near_miss_amount"])
            and all((URIRef(r["metric_iri"]), RDF.type, URIRef(target)) not in on for r in on_locals),
        "local_amounts_unchanged": unchanged_local,
        "source_definition_required": not without_evidence,
        "retrieval_cites_source": bool(proof and after)
            and {proof["table_label"], proof["definition_paragraph"], request["expected_cell"]}
            <= {c["location"] for c in after[0]["evidence"]},
    }
    result = {"query_arguments": {"class_iri": target, "year": year},
              "fibo_class_query": {"mapping_off": before, "mapping_on": after},
              "local_label_controls": local, "without_source_definition": without_evidence,
              "added_triples": len(added), "gate": gate}
    save(output / "report.json", result)
    require(all(gate.values()), "The FIBO retrieval control did not pass")
    print(gate, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.config.resolve(), args.output.resolve())
