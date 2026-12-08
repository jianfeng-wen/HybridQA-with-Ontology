"""Run the training-to-frozen-inference workflow on a declared TAT-QA sample."""
import argparse
from collections import Counter
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa.alignment import CandidateRetriever
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.react_agent import ACTIONS
from fibo_hybridqa.candidate.scoped_evidence import build_scope_links
from fibo_hybridqa.candidate.scoped_evidence_react import GRAPH, TEXT, evidence_mode
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.frozen_runtime import model_signature
from fibo_hybridqa.qa_operators import Selector, execute
from fibo_hybridqa.schema_workflow import export_owl, schema_draft
from fibo_hybridqa.table_interpretation import compact

from evaluate_fibo_holdout import freeze
from prepare_formal_evaluation import ENV, ROOT, TEST, adapt_context, digest, interpret, paths, read, save, sha, write_jsonl
from score_formal_evaluation import match
from validate_schema_pilot import reason


def prepare_sample(specs, datasets):
    sources, questions, references = {}, [], {}
    for spec in specs:
        split, uid = spec["split"], spec["uid"]
        raw = datasets[split][uid]
        source, prompts, supervision = adapt_context(raw, split)
        cid = source["context_id"]
        if cid in sources:
            raise ValueError(f"Duplicate context: {cid}")
        sources[cid] = source
        annotations = {q["id"]: q["annotations"] for q in supervision}
        locations, _ = compact(source)
        for item in spec["questions"]:
            case_id = item["id"]
            if case_id in references or not set(item["evidence"]) <= locations.keys():
                raise ValueError(f"Invalid case ID or evidence coordinates: {case_id}")
            if "order" in item:
                prompt, = (q for q in prompts if q["order"] == item["order"])
                question, gold = prompt["question"], annotations[prompt["id"]]
            else:
                question, gold = item["question"], item
            questions.append({"id": case_id, "context_id": cid, "question": question})
            references[case_id] = {"answer": gold["answer"], "scale": gold.get("scale", ""),
                                   "evidence": item["evidence"]}
    if not sources or not questions:
        raise ValueError("Each sample must have sources and questions")
    return sources, questions, references


def interpret_sample(directory, sources, questions):
    directory.mkdir(exist_ok=True, parents=True)
    write_jsonl(directory / "sources.jsonl", sources.values())
    write_jsonl(directory / "questions.jsonl", questions)
    profile = directory / "source_profile.json"
    freeze(profile, {"contexts": list(sources)})
    report = interpret(directory / "sources.jsonl", profile, "contexts", directory / "interpretation", ENV)
    if any(row["status"] != "success" for row in report["results"]):
        raise RuntimeError(f"Source interpretation failed: {directory / 'interpretation/summary.json'}")
    return [read(directory / "interpretation" / row["file"]) for row in report["results"]]


def analyze(task, records, questions, feedback):
    dimensions = Counter(d["kind"] for r in records for d in r["interpretation"]["dimensions"])
    routes = Counter(route(q["question"]) for q in questions)
    return {"task": task, "training_contexts": [r["context_id"] for r in records],
            "dimension_counts": dict(dimensions), "question_routes": dict(routes),
            "competency_questions": questions,
            "constraints": ["Preserve source coordinates and quotes", "Compare like periods, units and reporting bases",
                            "Keep FIBO candidates reviewable", "Abstain when required evidence is unavailable"],
            "previous_round_proposals": feedback}


def draft(requirements, records, index, namespace):
    relevant = {"subject", "metric", "unit", "scope", "asset_category", "measurement_basis",
                "accounting_policy", "asset_attribute"}
    retriever = CandidateRetriever(index)
    concepts = []
    allowed = set(requirements["dimension_counts"]) & relevant
    for record in records:
        cid = record["context_id"]
        for dim in record["interpretation"]["dimensions"]:
            kind = dim["kind"]
            if kind not in allowed:
                continue
            concepts.append({"concept_id": "concept:" + digest([cid, dim["id"]])[:20],
                             "label": dim["label"], "semantic_role": kind, "context_id": cid,
                             "evidence": dim["evidence"], "candidates": retriever.retrieve(dim["label"], 3)})
    return schema_draft(concepts, [], namespace), concepts


def build_graphs(directory, runtime, records):
    graphs, audit, checks = {}, {}, []
    for record in records:
        source, cid = record["source"], record["context_id"]
        _, graph, build_audit = runtime.build_views(record)
        graphs[cid], audit[cid] = graph, {"build": build_audit, "scope_links": build_scope_links(graph, source)}
        locations, _ = compact(source)
        by_source = {value["source_id"]: value["text"] for value in locations.values()}
        dims = {d["id"] for d in graph["dimensions"]}
        rows = graph["observations"]
        issues = []
        if graph["context_id"] != cid or not rows:
            issues.append("context_mismatch_or_empty_graph")
        if len(dims) != len(graph["dimensions"]) or len({o["id"] for o in rows}) != len(rows):
            issues.append("duplicate_graph_ids")
        for row in rows:
            if any(i not in dims for ids in row["bindings"].values() for i in ids):
                issues.append(f"unknown_dimension:{row['id']}")
            if (row["source_id"] not in by_source or not row["evidence"]
                    or any(e["source_id"] not in by_source or e["quote"] not in by_source[e["source_id"]]
                           for e in row["evidence"])):
                issues.append(f"invalid_provenance:{row['id']}")
        checks.append({"context_id": cid, "observations": len(rows), "dimensions": len(dims), "issues": issues})
    save(directory / "graphs.json", graphs)
    save(directory / "alignment_audit.json", audit)
    passed = all(not row["issues"] for row in checks)
    save(directory / "graph_validation.json", {"passed": passed, "contexts": checks})
    if not passed:
        raise RuntimeError(f"Graph validation failed: {directory / 'graph_validation.json'}")
    return graphs


ROUTES = {"graph_react": ACTIONS, "scoped_graph_react": GRAPH, "definition_react": TEXT}


def route(question):
    return {"graph": "scoped_graph_react", "definition": "definition_react", None: "graph_react"}[evidence_mode(question)]


def compose(runtime, graphs):
    probes = []
    for cid, graph in graphs.items():
        labels = {d["id"]: d["label"] for d in graph["dimensions"]}
        for row in graph["observations"]:
            if row["normalized_value"] is None or len(row["bindings"].get("metric", [])) != 1:
                continue
            selector = {k: labels[ids[0]] for k, ids in row["bindings"].items()
                        if k in Selector.model_fields and len(ids) == 1}
            result = execute(graph, {"operation": "lookup", "selectors": [selector]})
            if result["status"] == "answered" and result["operands"][0]["id"] == row["id"]:
                probes.append({"context_id": cid, "selector": selector, "cell": row["cell_id"],
                               "result": result["answer"]})
                break
    return {"routes": {name: adapter.json_schema() for name, adapter in ROUTES.items()},
            "inherited_registry": runtime.manifest["resources"]["registry"],
            "lookup_probes": probes, "validated": len(probes) == len(graphs)}


class PipelineRuntime(ScopedEvidenceRuntime):
    def __init__(self, release_path, env):
        super().__init__(release_path, env)
        self.catalog = read(ROOT / self.manifest["resources"]["workflow_functions"])

    def answer_candidate(self, graph, source, question, client):
        name = route(question)
        if not self.catalog["validated"] or name not in self.catalog["routes"]:
            raise ValueError(f"Unvalidated workflow route: {name}")
        return {**super().answer_candidate(graph, source, question, client), "workflow_route": name}


def predict(runtime, sources, questions, graphs, env):
    client = ModelClient(env)
    try:
        return [{"id": q["id"], "trace": runtime.answer_candidate(
            graphs[q["context_id"]], sources[q["context_id"]], q["question"], client)} for q in questions]
    finally:
        client.close()


def evaluate(predictions, references, sources):
    results = []
    for prediction in predictions:
        case_id, trace = prediction["id"], prediction["trace"]
        gold = references[case_id]
        execution = trace["execution"] or {}
        answer = execution.get("answer")
        locations, _ = compact(sources[trace["context_id"]])
        valid, invalid = set(), []
        for citation in execution.get("citations", []):
            key, quote = citation.get("location"), citation.get("quote")
            if key in locations and quote and quote.strip() and quote in locations[key]["text"]:
                valid.add(key)
            else:
                invalid.append(citation)
        correct = match(answer, gold) if gold["answer"] is not None else (
            answer is None and (trace.get("failure") or {}).get("code") == "abstained")
        results.append({"id": case_id, "context_id": trace["context_id"], "route": trace["workflow_route"],
                        "answer": answer, "reference": gold["answer"], "reference_scale": gold["scale"],
                        "answer_correct": correct, "valid_evidence": sorted(valid), "invalid_citations": invalid,
                        "missing_evidence": sorted(set(gold["evidence"]) - valid), "failure": trace.get("failure")})
    return {"cases": results, "total": len(results), "answered": sum(r["answer"] is not None for r in results),
            "strict_correct": sum(r["answer_correct"] for r in results),
            "correct_with_evidence": sum(r["answer_correct"] and not r["missing_evidence"] and
                                         not r["invalid_citations"] for r in results)}


def judge(report):
    proposals = []
    for case in report["cases"]:
        if (case["answer_correct"] and not case["missing_evidence"] and not case["invalid_citations"]):
            continue
        failure = case["failure"] or {}
        stage = failure.get("stage")
        target = {"retrieval": "graph_retrieval", "calculation": "functions",
                  "scoped_evidence": "evidence_alignment"}.get(stage, "agent_or_evidence_review")
        proposals.append({"case_id": case["id"], "target": target, "failure": failure,
                          "missing_evidence": case["missing_evidence"], "status": "pending_review"})
    return {"phase": "training", "proposals": proposals, "applied_repairs": []}


def pin(release, path, resources, extra_files=()):
    release = {**release, "resources": dict(release["resources"]), "files": dict(release["files"])}
    for key, file in resources.items():
        release["resources"][key] = file.relative_to(ROOT).as_posix()
    for file in [*resources.values(), *extra_files]:
        release["files"][file.relative_to(ROOT).as_posix()] = sha(file)
    freeze(path, release)


def table_digests(specs, data):
    return {digest(data[spec["split"]][spec["uid"]]["table"]["table"]) for spec in specs}


def load_datasets(specs):
    dev, train = paths()
    available = {"train": train, "dev": dev, "test_gold": TEST}
    selected = {s: available[s] for s in sorted({item["split"] for item in specs})}
    return selected, {s: {r["table"]["uid"]: r for r in read(path)} for s, path in selected.items()}


def infer(release_path, specs, data, directory, env):
    runtime = PipelineRuntime(release_path, env)
    seen = runtime.manifest["workflow"]
    if ({s["uid"] for s in specs} & set(seen["training_uids"])
            or table_digests(specs, data) & set(seen["training_table_digests"])):
        raise ValueError("Frozen inference sample overlaps the workflow training sources")
    freeze_path = directory / "inference_inputs.json"
    if (directory / "evaluation.json").exists():
        raise FileExistsError(f"Inference already completed: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    sources, questions, references = prepare_sample(specs, data)
    freeze(freeze_path, {"release_sha256": sha(release_path), "source_digest": digest(sources),
                         "question_digest": digest(questions), "reference_digest": digest(references)})
    records = interpret_sample(directory, sources, questions)
    graphs = build_graphs(directory, runtime, records)
    predictions = predict(runtime, sources, questions, graphs, env)
    write_jsonl(directory / "traces.jsonl", predictions)
    report = evaluate(predictions, references, sources)
    save(directory / "evaluation.json", report)
    return runtime.release_id, report


def run(config_path, output, feedback_path):
    if not output.is_relative_to(ROOT):
        raise ValueError("Output must be inside the project so its release resources can be pinned")
    config, env = read(config_path), dotenv_values(ENV)
    feedback = read(feedback_path) if feedback_path else {"phase": "training", "proposals": []}
    if feedback.get("phase") != "training":
        raise ValueError("Only training diagnoses may be carried forward")
    train_specs, inference_specs = config["train"], config["inference"]
    if {item["uid"] for item in train_specs} & {item["uid"] for item in inference_specs}:
        raise ValueError("Training and inference share a source UID")
    output.mkdir(parents=True, exist_ok=True)
    if (output / "run.json").exists():
        raise FileExistsError("Run is complete. Use a new output folder for a new run.")
    seed_path = ROOT / config["seed_release"]
    seed = read(seed_path)
    ScopedEvidenceRuntime(seed_path, env)
    dataset_paths, data = load_datasets(train_specs + inference_specs)
    train_tables = table_digests(train_specs, data)
    if train_tables & table_digests(inference_specs, data):
        raise ValueError("Training and inference share identical table content")
    freeze(output / "inputs.json", {
        "config_sha256": sha(config_path), "seed_release_sha256": sha(seed_path),
        "runner_sha256": sha(Path(__file__)), "datasets_sha256": {s: sha(path) for s, path in dataset_paths.items()},
        "model_configuration_sha256": model_signature(env), "feedback_sha256": sha(feedback_path) if feedback_path else None,
    })

    training = output / "training"
    sources, questions, references = prepare_sample(train_specs, data)
    print("Training: interpret sources and derive requirements", flush=True)
    records = interpret_sample(training, sources, questions)
    requirements = analyze(config["task"], records, questions, feedback["proposals"])
    save(training / "requirements.json", requirements)
    schema, candidates = draft(requirements, records, ROOT / seed["resources"]["fibo_ontology_index"], config["namespace"])
    save(training / "fibo_candidates.json", candidates)
    save(training / "schema.json", schema)
    export_owl(schema, training / "task.owl")
    print("Training: verify OWL, build graph and assemble ReAct tools", flush=True)
    validation = reason(training / "task.owl")
    save(training / "schema_validation.json", {"scope": "task_owl", "reasoner": "HermiT", **validation})
    if validation["status"] != "passed":
        save(training / "diagnosis.json", {"phase": "training", "proposals": [
            {"target": "schema", "failure": validation, "status": "pending_review"}], "applied_repairs": []})
        raise RuntimeError("Task schema reasoning did not pass")
    resources = {"schema": training / "schema.json"}
    pin(seed, training / "schema_release.json", resources)
    builder = ScopedEvidenceRuntime(training / "schema_release.json", env)
    graphs = build_graphs(training, builder, records)
    functions = compose(builder, graphs)
    save(training / "functions.json", functions)
    if not functions["validated"]:
        raise RuntimeError("Graph lookup probe failed in at least one training context")
    resources["workflow_functions"] = training / "functions.json"
    version = {**seed, "version": "pipeline-smoke-v1", "workflow": {
        "training_uids": sorted(item["uid"] for item in train_specs),
        "training_table_digests": sorted(train_tables),
    }}
    candidate_path = training / "candidate_release.json"
    pin(version, candidate_path, resources, [Path(__file__)])
    print("Training: run ReAct, score predictions and diagnose", flush=True)
    predictions = predict(PipelineRuntime(candidate_path, env), sources, questions, graphs, env)
    write_jsonl(training / "traces.jsonl", predictions)
    report = evaluate(predictions, references, sources)
    save(training / "evaluation.json", report)
    diagnosis = judge(report)
    save(training / "diagnosis.json", diagnosis)
    required_routes = {route(q["question"]) for q in questions}
    executed_routes = {r["route"] for r in report["cases"] if r["answer"] and r["valid_evidence"]}
    gate = {"required_routes": sorted(required_routes), "answered_with_citations_routes": sorted(executed_routes),
            "passed": required_routes <= executed_routes and not any(r["invalid_citations"] for r in report["cases"]),
            "pending_proposals": len(diagnosis["proposals"])}
    save(training / "freeze_gate.json", gate)
    if not gate["passed"]:
        raise RuntimeError("Training workflow smoke gate failed")
    release_path = output / "release.json"
    pin(version, release_path, resources, [Path(__file__), output / "inputs.json",
        *(training / name for name in ("requirements.json", "task.owl", "schema_validation.json",
                                       "graph_validation.json", "evaluation.json", "diagnosis.json", "freeze_gate.json"))])

    print("Frozen inference: rebuild graphs from separate sources and run ReAct", flush=True)
    release_id, final = infer(release_path, inference_specs, data, output / "inference", env)
    summary = {"status": "completed", "release_id": release_id, "release_sha256": sha(release_path),
               "training_contexts": len(train_specs), "inference_contexts": len(inference_specs),
               "training": {k: v for k, v in report.items() if k != "cases"},
               "inference": {k: v for k, v in final.items() if k != "cases"},
               "pending_training_proposals": len(diagnosis["proposals"])}
    save(output / "run.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/pipeline_smoke.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release", type=Path, help="Run inference only using this frozen workflow release")
    parser.add_argument("--feedback", type=Path, help="Previous training diagnosis to carry into requirements")
    args = parser.parse_args()
    if args.release:
        if args.feedback:
            parser.error("--feedback is available only for training")
        specs = read(args.config)["inference"]
        _, data = load_datasets(specs)
        _, report = infer(args.release.resolve(), specs, data, args.output.resolve(), dotenv_values(ENV))
        print({key: value for key, value in report.items() if key != "cases"}, flush=True)
    else:
        run(args.config.resolve(), args.output.resolve(), args.feedback.resolve() if args.feedback else None)
