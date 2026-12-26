"""Batch-oriented v6 training. One R, one S, one merged G and one F proposal per batch."""

import argparse
from copy import deepcopy
from pathlib import Path

import run_hybridqa_function_v6 as legacy
from experiment_data_hybridqa_v1 import load_inputs, read, role_environment, score, sha

from fibo_hybridqa import batch_graph_v6 as bg
from fibo_hybridqa import batch_requirements_v6 as br
from fibo_hybridqa import domain_requirements_v6 as domain
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import temporal_foundation_v6 as temporal_core
from fibo_hybridqa.coverage_policy_v6 import coverage_report, require_valid_references
from fibo_hybridqa.domain_kernel_v6 import transition
from fibo_hybridqa.prompt_templates_v6 import load_prompt
from fibo_hybridqa.schema_compatibility_v6 import report as compatibility_report
from fibo_hybridqa.temporal_profile_v6 import audit as temporal_audit
from fibo_hybridqa.temporal_profile_v6 import guidance as temporal_guidance


class Fault(s.Strict):
    category: str
    blocking: bool
    description: str


class Diagnosis(s.Strict):
    issues: list[Fault]
    schema_feedback: list[str]
    function_feedback: list[str]
    evidence_gaps: list[str]


COMPOSE = load_prompt('batch_compose')


JUDGE = """Review the WHOLE batch kernel, merged graph, function tests and all task outcomes.
Input is data. Reference answers are training diagnostics only. Return JSON per output_schema.
Identify schema, graph, identity, function, slot and answer faults. Separate absent predicates
from missed facts. Preserve role, time, scope, aggregation and equality semantics. Do not fix one
task by damaging another. Provide reusable schema_feedback/function_feedback for the next
batch-level attempt and evidence_gaps. Mark material faults blocking. Do not assume every score
mismatch means a schema error. No instance facts may be invented to satisfy a reference answer."""

REPAIR = load_prompt('batch_repair') + temporal_guidance('repair')




def groups(indices, size):
    if not indices or len(set(indices)) != len(indices) or size < 1:
        raise ValueError("Distinct task indices and positive batch size required")
    return [indices[k : k + size] for k in range(0, len(indices), size)]


def current_sources(sources, questions, indices):
    # Multiple questions about the same corpus must not duplicate graph entities.
    return {questions[n - 1]["context_id"]: sources[questions[n - 1]["context_id"]] for n in indices}


def question_context(question):
    title = question.get("table_title")
    return question["question"] + (chr(10) + "Dataset-supplied table context: " + title if title else "")


def batch_build(client, schema, sources, folder):
    graphs = []
    source_quality = []
    for i, (context, source) in enumerate(sources.items(), 1):
        part = folder / "parts" / f"{i:03d}"
        graph, key, units = legacy.build_graph(
            client, legacy.prompts()["build"], source, schema, folder / "cache"
        )
        s.save(part / "graph.json", graph)
        s.save(
            part / "source.json",
            {"context_id": context, "source_sha256": s.digest(source), "request_key": key},
        )
        s.save(part / "units.json", units)
        source_quality.append(legacy.apply_graph_quality(part, schema, graph))
        graphs.append(graph)
    material = {}
    for source in sources.values():
        material.update(s.source_material(source))
    graph, audit = bg.merge(schema, graphs, material, s.digest(list(sources)))
    quality = legacy.apply_graph_quality(folder, schema, graph)
    temporal = temporal_audit(schema, graph)
    s.save(folder / 'temporal_profile_audit.json', temporal)
    if not temporal['passed']:
        quality['passed'] = False
        quality.setdefault('issues', []).append({'code': 'temporal_profile_invalid', 'details': temporal['errors']})
        s.save(folder / 'graph_quality.json', quality)
    # A chunk need not instantiate every class in the shared Schema. Coverage is a
    # property of the complete batch graph. Do preserve quarantined reference failures.
    if any(not q.get("binding_passed", True) for q in source_quality):
        quality["passed"] = False
        quality["source_binding_failures"] = [
            i for i, q in enumerate(source_quality, 1) if not q.get("binding_passed", True)
        ]
        s.save(folder / "graph_quality.json", quality)
    failed_temporal_sources = [i for i, q in enumerate(source_quality, 1)
                               if not q.get('temporal_connectivity', {}).get('passed', True)]
    if failed_temporal_sources:
        quality['passed'] = False
        quality['source_temporal_failures'] = failed_temporal_sources
        issue = {'code': 'source_temporal_validation_failed', 'severity': 'critical',
                 'source_parts': failed_temporal_sources}
        quality['issues'].append(issue)
        combined = quality['temporal_connectivity']
        combined['merged_graph_passed'] = combined['passed']
        combined['passed'] = False
        combined['source_failures'] = failed_temporal_sources
        combined['errors'].append(issue)
        quality['critical_count'] = quality.get('critical_count', 0) + 1
        s.save(folder / 'graph_quality.json', quality)
    if 'temporal_connectivity' in quality:
        s.save(folder / 'temporal_foundation_audit.json', quality['temporal_connectivity'])
    from fibo_hybridqa.graph_execution_policy_v6 import POLICY, partition
    blocking, advisory = partition(quality.get('issues', []))
    quality.update(execution_policy=POLICY, execution_passed=not blocking,
                   blocking_issues=blocking, advisory_issues=advisory)
    s.save(folder / 'graph_quality.json', quality)
    s.save(folder / "merge.json", audit)
    s.save(folder / "graph.json", graph)
    legacy.export_graph(schema, graph, folder / "graph.ttl")
    return graph, quality


def function_proposal(
    client, schema, graph, questions, indices, requirements, previous, material, folder, feedback,
    *, candidate_functions=(),
):
    from fibo_hybridqa.function_composer_v6 import compose
    return compose(client, COMPOSE, {
        "tasks": [{"task": n, "question": questions[n-1]["question"],
                   "table_title": questions[n-1].get("table_title")} for n in indices],
        "requirements": requirements, "schema": schema, "graph": graph,
        "previous_feedback": feedback,
    }, schema, graph, previous, material, folder,
        lambda task: question_context(questions[task-1]), candidate_functions=candidate_functions)


def function_library(path):
    if path is None:
        return []
    raw = read(path)
    if isinstance(raw, dict):
        raw = raw.get('candidate_functions', raw.get('functions'))
    if not isinstance(raw, list):
        raise TypeError('Function library must contain a list of definitions or checkpoint candidate_functions')
    result = [s.FunctionDef.model_validate(f).model_dump() for f in raw]
    if len({f['id'] for f in result}) != len(result):
        raise ValueError('Duplicate IDs in imported function library')
    return result


def retained_candidates(previous, validated):
    index = {f['id']: f for f in previous}
    index.update({f['id']: deepcopy(f) for f in validated})
    return sorted(index.values(), key=lambda f: f['id'])


def run_functions(training, output, indices, library=None):
    """Continue F on an explicit saved S/G; import definitions, never historical scores."""
    if training.resolve() == output.resolve() or training.resolve() in output.resolve().parents:
        raise ValueError('Function continuation output must be outside its input artifact directory')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Function continuation requires a new output directory')
    sources, questions, gold, metric = load_inputs()
    schema = read(training/'schema.json')
    graph = read(training/'graph.json')
    material = {}
    requirements = None
    requirement_file = None
    for parent in (training, training.parent, training.parent.parent):
        if (parent/'material.json').exists():
            material.update(read(parent/'material.json'))
            break
    for parent in (training, training.parent, training.parent.parent):
        if (parent/'requirements.json').exists():
            requirement_file = parent/'requirements.json'
            requirements = read(requirement_file).get('requirements')
            break
    for source in current_sources(sources, questions, indices).values():
        material.update(s.source_material(source))
    schema = policy.check_schema(schema, material)
    s.check_graph({k: graph[k] for k in ('entities', 'object_facts', 'data_facts')}, schema, material)
    if library is None and (training/'functions.json').exists():
        library = training/'functions.json'
    candidates = function_library(library)
    from fibo_hybridqa.graph_quality_v6 import assess_graph_quality
    quality = graph.get('graph_quality') or assess_graph_quality(schema, graph)
    env = role_environment('main')
    manifest = {'mode': 'function_continuation_v6', 'indices': indices, 'protocol': protocol(),
                'inputs': {str(training/n): sha(training/n) for n in ('schema.json', 'graph.json')},
                'function_library': {'path': str(library), 'sha256': sha(library)} if library else None,
                'requirements': str(requirement_file) if requirement_file else None,
                'main_model': env['OPENAI_MODEL'], 'imported_functions': len(candidates),
                'uses_old_scores': False, 'input_graph_quality_passed': quality['passed']}
    s.save(output/'manifest.json', manifest)
    client = legacy.ModelClient(env)
    try:
        functions, _tests = function_proposal(client, schema, graph, questions, indices, requirements,
            [], material, output, {}, candidate_functions=candidates)
        results = answer(client, schema, graph, functions, questions, indices, gold, metric, output)
        report = read(output/'catalog_validation.json')
        summary = {'mode': 'function_continuation_v6', 'status': 'completed', 'indices': indices,
                   'functions': len(functions), 'reuse_covered_tasks': report['reuse']['covered_tasks'],
                   'generation_rounds': len(report['rounds']), 'results': results,
                   'input_graph_quality_passed': quality['passed'], 'adopted': False, 'freeze_ready': False}
        s.save(output/'summary.json', summary)
        return summary
    finally:
        client.close()


def answer(client, schema, graph, functions, questions, indices, gold, metric, folder):
    results = []
    for n in indices:
        q = questions[n - 1]
        try:
            trace = legacy.run_agent(
                client,
                legacy.prompts()["agent"],
                question_context(q),
                schema,
                graph,
                folder / "cache",
                functions=functions,
            )
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            trace = {"events": [], "error": str(exc)[:1500], "answer": ""}
        metrics = score(trace, gold[q["id"]], metric)
        item = {
            "task": n,
            "question_id": q["id"],
            "trace": trace,
            "metrics": metrics,
            "schema_sha256": s.digest(schema),
            "graph_sha256": s.digest(graph),
            "functions_sha256": s.digest(functions),
        }
        s.save(folder / "tasks" / f"{n:03d}.json", item)
        results.append(item)
    return results


def review(
    client, sources, schema, graph, functions, tests, results, requirements, questions, gold, folder
):
    tasks = [
        {
            "task": r["task"],
            "question": questions[r["task"] - 1]["question"],
            "reference": gold[r["question_id"]],
            "execution": r,
        }
        for r in results
    ]
    diagnosis, key = s.invoke(
        client,
        JUDGE,
        {
            "sources": list(sources.values()),
            "requirements": requirements,
            "schema": schema,
            "graph": graph,
            "functions": functions,
            "tests": tests,
            "tasks": tasks,
        },
        Diagnosis,
        lambda v: Diagnosis.model_validate(v).model_dump(),
        folder / "judge_cache",
    )
    from fibo_hybridqa.graph_execution_policy_v6 import advisory_review
    diagnosis = advisory_review(diagnosis)
    s.save(folder / "diagnosis.json", {"request_key": key, "diagnosis": diagnosis})
    return diagnosis


def protocol():
    modules = ("batch_graph_v6.py", "batch_requirements_v6.py", "typed_composition_v6.py", "function_composer_v6.py")
    root = Path(br.__file__).parent
    return {
        "mode": "batch_v6",
        "temporal_foundation": temporal_core.manifest(),
        "implementation": sha(Path(__file__)),
        "batch_modules": {n: sha(root / n) for n in modules},
        "prompts": s.digest([COMPOSE, JUDGE, REPAIR, br.REQUIREMENTS, br.DRAFT]),
        **legacy.inference_protocol(),
    }


def train(output, indices, batch_size=7, repair_budget=1, *, initial_function_library=None):
    sources, questions, gold, metric = load_inputs()
    questions = [{**q, "table_title": sources[q["context_id"]]["table"]["title"]} for q in questions]
    batches = groups(indices, batch_size)
    if any(n < 1 or n > len(questions) for n in indices) or repair_budget < 0:
        raise ValueError("Invalid training indices or repair budget")
    env = role_environment("main")
    judge_env = role_environment("judge")
    inputs = current_sources(sources, questions, indices)
    if any(src["split"] != "train" for src in inputs.values()):
        raise ValueError("Training batch contains nontraining source")
    manifest = {
        "mode": "batch_v6",
        "indices": indices,
        "batches": batches,
        "batch_size": batch_size,
        "repair_budget": repair_budget,
        "initial_function_library": ({'path': str(initial_function_library.resolve()),
                                       'sha256': sha(initial_function_library)} if initial_function_library else None),
        "main_model": env["OPENAI_MODEL"],
        "judge_model": judge_env["OPENAI_MODEL"],
        "model_config_sha256": {
            role: s.digest(
                {
                    key: config.get(key)
                    for key in (
                        "OPENAI_BASE_URL",
                        "LLM_PROTOCOL",
                        "LLM_MAX_TOKENS",
                        "LLM_THINKING",
                        "LLM_HTTP_PROXY",
                    )
                }
            )
            for role, config in (("main", env), ("judge", judge_env))
        },
        "build_policy": "schema_source_only_v2",
        "input_sha256": s.digest(
            [
                inputs,
                [{"id": questions[n - 1]["id"], "question": questions[n - 1]["question"]} for n in indices],
            ]
        ),
        "protocol": protocol(),
    }
    if (
        output.exists()
        and any(output.iterdir())
        and (not (output / "manifest.json").exists() or read(output / "manifest.json") != manifest)
    ):
        raise ValueError("Changed batch protocol or occupied output directory; choose a new directory")
    output.mkdir(parents=True, exist_ok=True)
    s.save(output / "manifest.json", manifest)
    client = legacy.ModelClient(env)
    judge = legacy.ModelClient(judge_env)
    schema = policy.check_schema(temporal_core.seed(), {})
    functions = []
    candidate_functions = function_library(initial_function_library)
    material = {}
    probes = []
    feedback = {}
    receipts = []
    try:
        for k, members in enumerate(batches, 1):
            folder = output / "batches" / f"{k:03d}"
            before = s.digest([schema, functions, candidate_functions])
            if (folder / "checkpoint.json").exists():
                checkpoint = read(folder / "checkpoint.json")
                if checkpoint["before"] != before:
                    raise ValueError("Broken batch kernel chain")
                for name, digest in checkpoint["files"].items():
                    if s.digest(read(folder / name)) != digest:
                        raise ValueError("Batch checkpoint artifact changed: " + name)
                schema = read(folder / "schema_adopted.json")
                functions = read(folder / "functions_adopted.json")
                candidate_functions = checkpoint.get('candidate_functions', [])
                if s.digest(candidate_functions) != checkpoint.get('candidate_functions_sha256'):
                    raise ValueError('Candidate function checkpoint artifact changed')
                material.update(read(folder / "material.json"))
                probes.extend(read(folder / "probes.json"))
                feedback = checkpoint["feedback"]
                receipts.append(checkpoint["receipt"])
                continue
            print("BATCH", k, members, flush=True)
            current = current_sources(sources, questions, members)
            candidate, req, coverage, all_material, current_material = br.draft(
                client, sources, questions, members, schema, material, folder, feedback, legacy.TASK_DESCRIPTION
            )
            material = all_material
            committed_schema = deepcopy(schema)
            committed_functions = deepcopy(functions)
            accepted = None
            round_probes = []
            diagnosis = None
            gate = None
            for attempt in range(repair_budget + 1):
                stage = folder / "attempts" / f"{attempt:03d}"
                s.save(stage / "schema.json", candidate)
                logical = legacy.schema_logic(candidate, stage)
                if not logical:
                    diagnosis = {
                        "issues": [{"category": "schema", "blocking": True, "description": "OWL rejected"}],
                        "schema_feedback": ["Fix OWL errors; see logical_validation"],
                        "function_feedback": [],
                        "evidence_gaps": [],
                    }
                    gate = {"blockers": ["logic"]}
                else:
                    graph, _quality = batch_build(client, candidate, current, stage)
                    working_functions = accepted["record"]["functions"] if accepted else committed_functions
                    generation_error = None
                    try:
                        proposed, tests = function_proposal(
                            client,
                            candidate,
                            graph,
                            questions,
                            members,
                            req,
                            working_functions,
                            material,
                            stage,
                            diagnosis or feedback,
                            candidate_functions=candidate_functions,
                        )
                        candidate_functions = retained_candidates(candidate_functions, proposed)
                    except s.ModelResponseValidationError as exc:
                        generation_error = {"error": str(exc)[:2000], "request_key": exc.request_key}
                        s.save(stage / "function_error.json", generation_error)
                        proposed = working_functions
                        tests = []
                    results = answer(
                        client, candidate, graph, proposed, questions, members, gold, metric, stage
                    )
                    record = {"schema": candidate, "functions": proposed, "graph": graph, "tests": tests}
                    current_probes = [{**p, "graph": graph} for p in round_probes]
                    regressions = legacy.replay_probes(candidate, proposed, probes + current_probes)
                    gate = transition(committed_schema, working_functions, record, regressions, True)
                    s.save(stage / "gate.json", gate)
                    diagnosis = review(
                        judge,
                        current,
                        candidate,
                        graph,
                        proposed,
                        tests,
                        results,
                        req,
                        questions,
                        gold,
                        stage,
                    )
                    if generation_error:
                        diagnosis["issues"].append(
                            {
                                "category": "function",
                                "blocking": True,
                                "description": generation_error["error"],
                            }
                        )
                        s.save(
                            stage / "diagnosis.json",
                            {"diagnosis": diagnosis, "function_error": generation_error},
                        )
                    composition_report = stage / 'catalog_validation.json'
                    if composition_report.exists():
                        blocked = read(composition_report).get('blocking_tasks', [])
                        if blocked:
                            diagnosis['issues'].append({'category': 'function', 'blocking': True,
                                'description': 'No executed complete function test for tasks '+str(blocked)})
                            s.save(stage / 'diagnosis.json', {'diagnosis': diagnosis})
                    if gate["schema_status"] == "adopted":
                        accepted = {
                            "record": record,
                            "results": results,
                            "coverage": coverage,
                            "attempt": attempt,
                            "diagnosis": diagnosis,
                        }
                        round_probes.extend(legacy.stage_probes("batch" + str(k), record))
                if not any(i["blocking"] for i in diagnosis["issues"]) and accepted:
                    break
                if attempt == repair_budget:
                    break

                def validate_revision(
                    v,
                    candidate=candidate,
                    material=material,
                    committed_schema=committed_schema,
                    req=req,
                    current_material=current_material,
                ):
                    # Uncommitted additions may be revised. Prior committed signatures remain protected.
                    sc = policy.patch_schema(candidate, v["schema_patch"], material)
                    legacy.guard_schema(committed_schema, sc)
                    for values in v["schema_patch"].values():
                        if isinstance(values, list):
                            for obj in values:
                                if isinstance(obj, dict) and "evidence" in obj:
                                    s.check_evidence(obj["evidence"], material)
                                    if not any(r["source_id"] in current_material for r in obj["evidence"]):
                                        raise ValueError(
                                            "Revised definitions require current batch evidence"
                                        )
                    require_valid_references(coverage_report(req, sc, v["coverage"]))
                    from fibo_hybridqa.requirements_v6 import (
                        changed_design_classes,
                        check_modeling_design,
                    )
                    check_modeling_design(sc, v['modeling_decisions'], changed_design_classes(v['schema_patch']))
                    return v

                revision, key = s.invoke(
                    client,
                    REPAIR,
                    {
                        "requirements": req,
                        "corpora": list(current.values()),
                        "schema": candidate,
                        "feedback": diagnosis,
                        "committed_schema": committed_schema,
                    },
                    domain.bound_contract(legacy.Draft, req, "coverage"),
                    validate_revision,
                    stage / "repair_cache",
                )
                revised = policy.patch_schema(candidate, revision["schema_patch"], material)
                s.save(stage / 'temporal_revision_audit.json', temporal_core.integration_report(
                    revised, revision['temporal_bindings'], req, revision['coverage']))
                s.save(stage / 'schema_revision_compatibility.json', compatibility_report(candidate, revised))
                candidate = revised
                coverage = revision["coverage"]
                s.save(stage / "revision.json", {"request_key": key, "revision": revision})
            new_probes = []
            if accepted:
                record = accepted["record"]
                schema = record["schema"]
                functions = record["functions"]
                for n in members:
                    task_record = {**record, "tests": [t for t in record["tests"] if t["task"] == n]}
                    new_probes.extend(legacy.stage_probes(str(n), task_record))
                new_probes = legacy.committed_probes(new_probes, functions)
                probes.extend(new_probes)
                last_diagnosis = accepted["diagnosis"]
                receipt = {
                    "batch": k,
                    "indices": members,
                    "adopted": True,
                    "attempt": accepted["attempt"],
                    "graph_sha256": s.digest(record["graph"]),
                    "em": sum(x["metrics"]["em"] for x in accepted["results"]) / len(members),
                    "f1": sum(x["metrics"]["f1"] for x in accepted["results"]) / len(members),
                    "graph_quality_passed": record["graph"]["graph_quality"]["passed"],
                    "graph_execution_passed": record["graph"]["graph_quality"].get('execution_passed', False),
                    "strict_review_passed": not any(i.get('review_blocking', i['blocking'])
                                                  for i in last_diagnosis['issues']),
                    "review_passed": not any(x["blocking"] for x in last_diagnosis["issues"]),
                }
                s.save(folder / "graph_adopted.json", record["graph"])
            else:
                receipt = {
                    "batch": k,
                    "indices": members,
                    "adopted": False,
                    "blockers": gate,
                    "em": 0,
                    "f1": 0,
                    "graph_quality_passed": False,
                    "review_passed": False,
                }
            feedback = diagnosis
            files = {
                "schema_adopted.json": schema,
                "functions_adopted.json": functions,
                "material.json": material,
                "probes.json": new_probes,
            }
            for name, value in files.items():
                s.save(folder / name, value)
            if accepted:
                files["graph_adopted.json"] = accepted["record"]["graph"]
            checkpoint = {
                "before": before,
                "files": {n: s.digest(v) for n, v in files.items()},
                "feedback": feedback,
                "receipt": receipt,
                "candidate_functions": candidate_functions,
                "candidate_functions_sha256": s.digest(candidate_functions),
            }
            s.save(folder / "checkpoint.json", checkpoint)
            receipts.append(receipt)
            s.save(output / "schema_final.json", schema)
            s.save(output / "functions_final.json", functions)
            print("BATCH DONE", k, receipt["adopted"], len(functions), flush=True)
        total = sum(len(r["indices"]) for r in receipts)
        summary = {
            "status": "completed",
            "mode": "batch_v6",
            "completed": total,
            "expected": len(indices),
            "functions": len(functions),
            "candidate_functions": len(candidate_functions),
            "batches": receipts,
            "em": sum(r["em"] * len(r["indices"]) for r in receipts) / total,
            "f1": sum(r["f1"] * len(r["indices"]) for r in receipts) / total,
            "freeze_ready": bool(functions) and all(r["adopted"] and r["review_passed"] for r in receipts),
        }
        s.save(output / "schema_final.json", schema)
        s.save(output / "functions_final.json", functions)
        s.save(output / "summary.json", summary)
        return summary
    finally:
        client.close()
        judge.close()


def frozen(training, output, split, indices=None):
    if (
        training.resolve() == output.resolve()
        or training.resolve() in output.resolve().parents
        or output.resolve() in training.resolve().parents
    ):
        raise ValueError("Frozen output must be separate from training")
    status = read(training / "summary.json")
    if status["mode"] != "batch_v6" or not status["freeze_ready"]:
        raise ValueError("Batch training must be complete and freeze-ready")
    train_manifest = read(training / "manifest.json")
    sources, questions, gold, metric = load_inputs(split)
    questions = [{**q, "table_title": sources[q["context_id"]]["table"]["title"]} for q in questions]
    indices = (
        indices
        if indices is not None
        else (train_manifest["indices"] if split == "train" else list(range(1, len(questions) + 1)))
    )
    batches = groups(indices, train_manifest["batch_size"])
    if any(n < 1 or n > len(questions) for n in indices):
        raise ValueError("Frozen batch index out of range")
    schema = read(training / "schema_final.json")
    functions = read(training / "functions_final.json")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a fresh frozen batch output directory")
    output.mkdir(parents=True, exist_ok=True)
    s.save(
        output / "manifest.json",
        {
            "split": split,
            "indices": indices,
            "batches": batches,
            "schema": s.digest(schema),
            "functions": s.digest(functions),
            "protocol": protocol(),
        },
    )
    env = role_environment("main")
    if env.get('GRAPH_EXPERIENCE_MODE') != 'off':
        env['GRAPH_EXPERIENCE_MODE'] = 'read_only'
    client = legacy.ModelClient(env)
    results = []
    try:
        for k, members in enumerate(batches, 1):
            folder = output / "batches" / f"{k:03d}"
            graph, _ = batch_build(client, schema, current_sources(sources, questions, members), folder)
            results.extend(
                answer(client, schema, graph, functions, questions, members, gold, metric, folder)
            )
        summary = {
            "mode": "batch_frozen_v6",
            "status": "completed",
            "completed": len(results),
            "em": sum(r["metrics"]["em"] for r in results) / len(results),
            "f1": sum(r["metrics"]["f1"] for r in results) / len(results),
        }
        s.save(output / "summary.json", summary)
        return summary
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--indices", type=int, nargs="+", default=list(range(1, 36)))
    parser.add_argument("--batch-size", type=int, default=7)
    parser.add_argument("--repair-budget", type=int, default=1)
    parser.add_argument('--function-library', type=Path)
    args = parser.parse_args()
    train(args.output, args.indices, args.batch_size, args.repair_budget,
          initial_function_library=args.function_library)
