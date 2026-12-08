"""Compare real ReAct lookup with and without an audited FIBO class tool."""
import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values
from rdflib.compare import isomorphic
from rdflib import Graph

from fibo_hybridqa import fibo_metric_mapping as typing
from fibo_hybridqa import fibo_react_lookup as agent
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.frozen_runtime import model_signature
from fibo_hybridqa.table_interpretation import compact

from evaluate_monetary_real import read_lines
from run_feedback_pipeline import require
from run_pipeline import ENV, ROOT, digest, read, save, sha, write_jsonl

CONFIG = ROOT / "configs/fibo_react_ebitda.json"
ARMS = ("local", "local_plus_fibo")


def load_views(config):
    run = ROOT / config["typing_run"]
    typing_config = ROOT / config["typing_config"]
    previous = read(run / "manifest.json")
    require(previous["config_sha256"] == sha(typing_config), "Typing configuration changed")
    mapping_config = read(typing_config)
    files = {"release": ROOT / mapping_config["release"], "source": run / "construction/sources.jsonl",
             "graph": run / "construction/graphs.json",
             "rdf_off": run / "mapping_off.ttl", "rdf_on": run / "mapping_on.ttl", "review": run / "mapping_review.json"}
    require(previous["release_sha256"] == sha(files["release"]), "Baseline release changed")
    source, = read_lines(files["source"])
    require(previous["source_digest"] == digest(source), "Source changed")
    graph = read(files["graph"])[source["context_id"]]
    mapping = mapping_config["mapping"]
    review = read(files["review"])
    require(review["mapping"] == mapping and review["source_proof"] == typing.proof_for(source, mapping),
            "Mapping review does not match source")
    rebuilt = [typing.project(graph, source, mapping, enabled=flag) for flag in (False, True)]
    off, on = (Graph().parse(files[k], format="turtle") for k in ("rdf_off", "rdf_on"))
    require(isomorphic(rebuilt[0][0], off) and isomorphic(rebuilt[1][0], on),
            "RDF files no longer match the source graph")
    require(len(rebuilt[1][2]) == 1, "This comparison uses one reviewed mapping")
    descriptor = {"class_iri": mapping["target_class"], "label": review["ontology"]["labels"][0],
                  "definition": review["ontology"]["definitions"][0],
                  "applies_to": "The base measure before interest, tax, depreciation and amortization.",
                  "excluded_labels": mapping["excluded_labels"]}
    return source, graph, (off, rebuilt[0][1]), (on, rebuilt[1][1]), descriptor, files


def score(case, trace, source):
    result = trace["execution"] or {}
    answer = result.get("answer")
    locations, _ = compact(source)
    valid = {c["location"] for c in result.get("citations", [])
             if c["location"] in locations and c["quote"] in locations[c["location"]]["text"] and c["quote"].strip()}
    class_events = [e for e in trace["events"]
                    if (e.get("action") or {}).get("action") == "lookup_fibo_class"]
    value_ok = answer is not None and Decimal(answer["value"]) == Decimal(case["answer"])
    cell_ok = result.get("cell") == case["cell"] and result.get("year") == case["year"]
    evidence_ok = (set(case["evidence"]) <= valid
                   and len(valid) == len(result.get("citations", [])))
    return {"id": case["id"], "cohort": case["cohort"], "question": case["question"], "answer": answer,
            "expected_value": case["answer"], "expected_cell": case["cell"], "selected_cell": result.get("cell"),
            "selected_tool": result.get("tool"), "selected_class_iri": result.get("class_iri"),
            "class_attempts": [e["action"]["class_iri"] for e in class_events],
            "valid_evidence": sorted(valid), "missing_evidence": sorted(set(case["evidence"]) - valid),
            "checks": {"amount": value_ok, "observation_and_year": cell_ok, "evidence": evidence_ok},
            "passed": value_ok and cell_ok and evidence_ok, "failure": trace["failure"]}


def run(config_path, output):
    require(not output.exists() or not any(output.iterdir()), "Choose an empty output directory")
    config = read(config_path)
    cases = config["cases"]
    require(cases and len({r["id"] for r in cases}) == len(cases), "Duplicate or empty cases")
    source, graph, local, mapped, descriptor, files = load_views(config)
    output.mkdir(parents=True, exist_ok=True)
    env = dotenv_values(ENV)
    save(output / "manifest.json", {"config_sha256": sha(config_path),
        "model_configuration_sha256": model_signature(env), "sources": {k: sha(v) for k, v in files.items()},
        "context_id": source["context_id"], "case_count": len(cases), "arms": list(ARMS)})
    rows = []
    client = ModelClient(env)
    try:
        for index, case in enumerate(cases):
            # Alternate arm order to avoid always running one arm first.
            for arm in (ARMS if index % 2 == 0 else ARMS[::-1]):
                trace = agent.run(graph, source, local, mapped if arm == "local_plus_fibo" else None,
                                  descriptor, case["question"], client)
                rows.append({"arm": arm, "case_id": case["id"], "trace": trace,
                             "score": score(case, trace, source)})
                print(arm, case["id"], rows[-1]["score"]["selected_tool"], rows[-1]["score"]["passed"], flush=True)
    finally:
        client.close()
        write_jsonl(output / "traces.jsonl", rows)
    results = {}
    for arm in ARMS:
        candidates = [row["score"] for row in rows if row["arm"] == arm]
        counts = Counter(r["cohort"] for r in candidates)
        results[arm] = {"total": len(candidates), "passed": sum(r["passed"] for r in candidates),
                        "cohorts": {kind: {"total": n, "passed": sum(r["passed"] for r in candidates
                                                                    if r["cohort"] == kind)} for kind, n in counts.items()},
                        "class_tool_attempted_cases": sum(bool(r["class_attempts"]) for r in candidates),
                        "class_tool_final_cases": sum(r["selected_tool"] == "lookup_fibo_class" for r in candidates),
                        "near_miss_wrongly_used_class": sum(r["selected_tool"] == "lookup_fibo_class" for r in candidates
                                                            if r["cohort"] == "near_miss")}
    save(output / "report.json", {"arms": results, "cases": [{"arm": row["arm"], **row["score"]} for row in rows]})
    print(results, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=CONFIG)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    run(args.config.resolve(), args.output.resolve())
