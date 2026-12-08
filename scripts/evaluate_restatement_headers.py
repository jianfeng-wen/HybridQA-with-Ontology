"""Build a candidate restatement release and verify source-specific controls."""
import argparse
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa import monetary_feedback as money
from fibo_hybridqa import reporting_basis_workflow as basis
from fibo_hybridqa import restatement_headers as headers
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.schema_workflow import export_owl

from evaluate_monetary_real import read_lines
from run_feedback_pipeline import require
from run_narrative_inference import infer
from run_pipeline import ENV, ROOT, evaluate, load_datasets, pin, prepare_sample, read, reason, save, sha, table_digests

CONFIG = ROOT / "configs/restatement_header_revision.json"


def controls(source, graph, schema, function, spec, header, evidence):
    cells = spec["operands"]
    call = basis.BasisCall(action="calculate", operation="difference", cells=cells)
    heading = header["header"]
    tokens = heading[1:].split("c")
    amount = Decimal(spec["answer"])

    def test(name, text, change_note=None):
        modified = deepcopy(source)
        cell = next(c for c in modified["table"]["cells"] if (c["row"], c["column"]) == tuple(map(int, tokens)))
        cell["raw_text"] = text
        note = modified["paragraphs"][int(evidence[1:])]
        if change_note is not None:
            note["text"] = change_note(note["text"])
        enriched, _, audit = headers.bind(graph, modified, schema)
        parsed, = (item for item in audit if item["header"] == heading)
        if parsed["status"] == "comparable":
            result = money.execute(function, headers.tool_view(enriched), modified, spec["question"], call, schema)
            passed = (bool(result["answer"]) and Decimal(result["answer"]["value"]) == amount
                      and {heading, evidence, *cells} <= {c["location"] for c in result["citations"]})
        else:
            reject = headers.prerequisite(enriched, modified, spec["question"], audit)
            result = reject["execution"] if reject else None
            indexed = {r["cell_id"]: r for r in enriched["observations"]}
            passed = (result is not None and result["answer"] is None
                      and result["failure"]["code"] == parsed["reason"]
                      and {heading, *cells} <= {c["location"] for c in result["citations"]}
                      and all(not indexed[key].get(basis.FIELD) for key in cells))
        return {"case": name, "header_text": text, "audit": parsed, "result": result, "passed": passed}

    year, marker = header["year"], header["footnote_id"]
    prefix = f"(Restated){marker} {year}"
    suffix = f"{year} (Restated){marker}"
    return [test("year_first", suffix), test("marker_first", prefix),
            test("note_removed", prefix, lambda _: ""),
            test("wrong_note_number", f"(Restated)99 {year}"),
            test("wrong_disclosed_year", prefix,
                 lambda text: text.replace(f"31 March {year}", f"31 March {year - 1}"))]


def run(config_path, output):
    require(output.is_relative_to(ROOT) and (not output.exists() or not any(output.iterdir())), "Choose a new project output")
    config = read(config_path)
    parent = ROOT / config["parent_release"]
    env = dotenv_values(ENV)
    runtime = ScopedEvidenceRuntime(parent, env)
    schema = deepcopy(runtime.schema)
    schema["schema_version"] = "task-verified-restatement-header-v1"
    schema["instance_constraints"]["restatement_headers"] = deepcopy(headers.CONTRACT)
    function = read(ROOT / runtime.manifest["resources"]["monetary_function"])

    previous = ROOT / config["previous_holdout"]
    previous_cfg = ROOT / config["previous_config"]
    manifest = read(previous / "manifest.json")
    require(manifest["config_sha256"] == sha(previous_cfg) and manifest["release_sha256"] == sha(parent),
            "Development snapshot differs from the frozen evaluation")
    specs = read(previous_cfg)["inference"]
    dev_context = next(s for s in specs if any(q["id"] == config["development_case"] for q in s["questions"]))
    dev = next(q for q in dev_context["questions"] if q["id"] == config["development_case"])
    cid = f"{dev_context['split']}:{dev_context['uid']}"
    graphs = read(previous / "inference/graphs.json")
    source = next(row for row in read_lines(previous / "inference/sources.jsonl") if row["context_id"] == cid)
    loc, _ = headers.compact(source)
    candidate, = list(headers.candidates(loc, schema["instance_constraints"]["restatement_headers"]["header_rows"]))

    output.mkdir(parents=True, exist_ok=True)
    schema_file = output / "schema.json"
    save(schema_file, schema)
    export_owl(schema, output / "task.owl")
    validation = reason(output / "task.owl")
    save(output / "schema_validation.json", validation)
    require(validation["status"] == "passed", "Task OWL did not pass")
    checks = controls(source, graphs[cid], schema, function, dev, candidate, dev["basis_evidence"][-1])
    save(output / "header_controls.json", checks)
    require(all(row["passed"] for row in checks), "Paired header or negative control failed")

    new = [config["outside_layout"], config["outside_lookup"]]
    _, data = load_datasets([*specs, *new])
    require(not ({s["uid"] for s in specs} & {s["uid"] for s in new} or table_digests(specs, data) & table_digests(new, data)),
            "The raw outside-layout controls overlap the development cohort")
    raw_specs = [{**dev_context, "questions": [dev]}, {**new[0], "questions": []}, new[1]]
    sources, questions, references = prepare_sample(raw_specs, data)
    seed = {**runtime.manifest, "version": "verified-restatement-header-v1"}
    tracked = [Path(__file__), Path(headers.__file__), ROOT / "scripts/run_narrative_inference.py", config_path]
    candidate_file = output / "candidate_release.json"
    pin(seed, candidate_file, {"schema": schema_file}, tracked)
    runtime = ScopedEvidenceRuntime(candidate_file, env)
    print("Rebuild repaired report and outside-layout reports from raw sources", flush=True)
    result_dir = output / "raw_replay"
    built, predictions = infer(runtime, sources, questions, result_dir, env)
    evaluations = evaluate(predictions, references, sources)
    save(result_dir / "evaluation.json", evaluations)
    timeline = read(result_dir / "restatement_headers.json")
    pilot = new[0]
    outside_id = f"{pilot['split']}:{pilot['uid']}"
    independent = [entry for entry in timeline[outside_id] if entry["header"] == pilot["header"]]
    observed = [row["cell_id"] for row in built[outside_id]["observations"]
                if row.get(basis.FIELD, {}).get("paragraph") == pilot["paragraph"]]
    cases = evaluations["cases"]
    gate = {
        "both_header_orders_and_negative_controls": all(row["passed"] for row in checks),
        "raw_replay_answers_and_citations": all(row["answer_correct"] and not row["invalid_citations"]
                                               and not row["missing_evidence"] for row in cases),
        "outside_compact_header_verified_only_within_column": len(independent) == 1
            and independent[0]["status"] == "column_verified"
            and independent[0]["paragraph"] == pilot["paragraph"]
            and bool(observed) and all(cell.endswith("c2") for cell in observed),
    }
    report = {"gate": gate, "raw_cases": cases, "outside_header": independent, "outside_bound_observations": observed,
              "parent_release_sha256": sha(parent)}
    save(output / "report.json", report)
    print(gate, flush=True)
    require(all(gate.values()), "Raw-source acceptance failed")
    pin(seed, output / "release.json", {"schema": schema_file}, [*tracked, output / "schema_validation.json",
        output / "header_controls.json", output / "report.json", output / "task.owl"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.config.resolve(), args.output.resolve())
