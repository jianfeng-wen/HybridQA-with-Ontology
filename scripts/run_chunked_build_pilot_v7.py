"""Fixed-S/F diagnostic pilot for chunked Build on selected training questions."""
from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import json

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.owl_export_v4_policy import export_graph
from experiment_data_hybridqa_v1 import (
    ROOT,
    load_inputs,
    model_roles,
    read,
    role_environment,
    score,
    sha,
)
import run_hybridqa_function_v6 as driver


TRAINING = ROOT / "outputs/hybridqa_football_35_15_v6/train"
DEFAULT_OUTPUT = ROOT / "outputs/chunked_build_pilot_v7_20261211"
DEFAULT_INDICES = [7, 33, 35]


def probe_history(training):
    training = Path(training)
    probes = read(training / "probes.json")
    extra = training / "probes_backfilled_v7.json"
    if extra.exists():
        value = read(extra)
        probes.extend(value.get("probes", value))
    return probes


def answer_one(
    client,
    prompts,
    index,
    question,
    source,
    schema,
    functions,
    probes,
    output,
    agent_cache_tag=None,
):
    schema = deepcopy(schema)
    functions = deepcopy(functions)
    folder = Path(output) / "questions" / f"{index:03d}"
    cache = folder / "cache"
    schema_sha = s.digest(schema)
    function_sha = s.digest(functions)
    try:
        graph, key, units = driver.build_graph(
            client, prompts["build"], deepcopy(source), schema, cache
        )
        s.save(folder / "source_units.json", units)
        s.save(
            folder / "graph.json",
            {
                "context_id": source["context_id"],
                "schema_sha256": schema_sha,
                **graph,
            },
        )
        export_graph(schema, graph, folder / "graph.ttl")
        agent_functions, registry = driver.current_graph_catalog(
            client,
            functions,
            schema,
            graph,
            [],
            folder,
            history=probes,
        )
        agent_cache = cache
        if agent_cache_tag:
            agent_cache = cache / ("agent_" + agent_cache_tag)
        trace = driver.run_agent(
            client,
            prompts["agent"],
            question["question"],
            schema,
            graph,
            agent_cache,
            functions=agent_functions,
        )
        s.save(folder / "agent_trace.json", trace)
        if schema_sha != s.digest(schema) or function_sha != s.digest(functions):
            raise RuntimeError("Fixed S/F mutated during diagnostic pilot")
        chunking = graph.get("chunking") or {}
        audit = graph.get("chunk_audit") or {}
        return {
            "status": "completed",
            "sequence": index,
            "question_id": question["id"],
            "context_id": source["context_id"],
            "graph_request_key": key,
            "chunk_count": chunking.get("chunk_count", len(chunking.get("chunks", []))),
            "chunk_coverage_complete": audit.get("coverage_complete"),
            "chunk_audit_status": audit.get("status"),
            "merge_conflict_count": len(
                (graph.get("merge_ledger") or {}).get("conflicts", [])
            ),
            "entity_count": len(graph.get("entities", [])),
            "object_fact_count": len(graph.get("object_facts", [])),
            "data_fact_count": len(graph.get("data_facts", [])),
            "quarantined_count": len(graph.get("quarantined", [])),
            "binding_issue_count": len(graph.get("binding_issues", [])),
            "available_function_count": len(
                registry.get("available_function_ids", [])
            ),
            "available_function_ids": registry.get("available_function_ids", []),
            "answer": trace.get("answer"),
            "abstained": trace.get("abstained"),
            "agent_reason": trace.get("reason"),
            "metrics": None,
        }
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ArithmeticError,
        RuntimeError,
    ) as exc:
        return {
            "status": "failed",
            "sequence": index,
            "question_id": question["id"],
            "context_id": source["context_id"],
            "error_type": type(exc).__name__,
            "error": str(exc)[:4000],
        }


def run(
    output,
    training,
    indices,
    allow_engineering_update=False,
    recompute=None,
    agent_cache_tag=None,
    pairwise_mode=None,
    pairwise_threshold=None,
    pairwise_max_candidates=None,
    allow_seeded_cache=False,
):
    output = Path(output)
    training = Path(training)
    existing = output.exists() and any(output.iterdir())
    seeded_cache_only = existing and all(
        "cache" in path.relative_to(output).parts
        for path in output.rglob("*")
        if path.is_file()
    )
    if (
        existing
        and not (output / "pilot_manifest.json").exists()
        and not (allow_seeded_cache and seeded_cache_only)
    ):
        raise ValueError("Pilot output directory is not empty: " + str(output))
    output.mkdir(parents=True, exist_ok=True)
    sources, questions, gold, metric = load_inputs("train")
    schema = read(training / "schema_final.json")
    functions = read(training / "functions_final.json")
    prompts = driver.prompts()
    probes = probe_history(training)
    recompute = set(recompute or [])
    pairwise_overrides = {
        key: value
        for key, value in {
            "ENTITY_PAIRWISE_MODE": pairwise_mode,
            "ENTITY_PAIRWISE_THRESHOLD": pairwise_threshold,
            "ENTITY_PAIRWISE_MAX_CANDIDATES": pairwise_max_candidates,
        }.items()
        if value is not None
    }
    protocol = {
        "version": "chunked-build-diagnostic-pilot-v7",
        "mode": "diagnostic_only",
        "indices": indices,
        "training": str(training),
        "build_mode": "chunked",
        "function_registry_mode": "current_graph",
        "schema_sha256": s.digest(schema),
        "functions_sha256": s.digest(functions),
        "recompute": sorted(recompute),
        "agent_cache_tag": agent_cache_tag,
        "pairwise_overrides": pairwise_overrides,
        "allow_seeded_cache": allow_seeded_cache,
        "model_roles": model_roles(),
        "implementation": driver.inference_protocol(),
        "selection_manifest_sha256": sha(
            ROOT / "outputs/hybridqa_football_35_15_v6/prepared/selection_manifest.json"
        ),
        "updates_schema_or_functions": False,
        "repair_enabled": False,
        "gold_usage": "parent scoring only after the Agent trajectory is saved",
    }
    manifest_path = output / "pilot_manifest.json"
    if manifest_path.exists():
        existing_protocol = read(manifest_path)
        if existing_protocol != protocol:
            ignored = {
                "implementation",
                "recompute",
                "agent_cache_tag",
                "pairwise_overrides",
                "allow_seeded_cache",
            }
            old_settings = {
                key: value
                for key, value in existing_protocol.items()
                if key not in ignored
            }
            new_settings = {
                key: value for key, value in protocol.items() if key not in ignored
            }
            if not allow_engineering_update or old_settings != new_settings:
                raise ValueError("Existing pilot protocol differs")
            revision = output / "implementation_revisions"
            revision.mkdir(exist_ok=True)
            s.save(revision / (s.digest(existing_protocol) + ".json"), existing_protocol)
    elif existing and not (allow_seeded_cache and seeded_cache_only):
        raise ValueError("Pilot output directory is not empty: " + str(output))
    s.save(manifest_path, protocol)
    env = role_environment("main")
    env["BUILD_MODE"] = "chunked"
    env["FUNCTION_REGISTRY_MODE"] = "current_graph"
    env.update(pairwise_overrides)
    client = ModelClient(env)
    rows = []
    try:
        for index in indices:
            question = questions[index - 1]
            folder = output / "questions" / f"{index:03d}"
            result_path = folder / "result.json"
            result = None
            if result_path.exists():
                result = read(result_path)
                if result.get("status") == "failed" or index in recompute:
                    archive = folder / "failed_attempts"
                    archive.mkdir(parents=True, exist_ok=True)
                    count = len(list(archive.glob("result_*.json"))) + 1
                    result_path.replace(archive / f"result_{count:03d}.json")
                    result = None
            if result is None:
                print("CHUNKED PILOT " + str(index), flush=True)
                result = answer_one(
                    client,
                    prompts,
                    index,
                    question,
                    sources[question["context_id"]],
                    schema,
                    functions,
                    probes,
                    output,
                    agent_cache_tag=agent_cache_tag,
                )
                if result["status"] == "completed":
                    trace = read(folder / "agent_trace.json")
                    result["metrics"] = score(trace, gold[question["id"]], metric)
                s.save(result_path, result)
            rows.append(result)
            completed = [row for row in rows if row["status"] == "completed"]
            summary = {
                "status": "completed" if len(rows) == len(indices) else "running",
                "completed": len(completed),
                "failed": len(rows) - len(completed),
                "expected": len(indices),
                "em": (
                    sum(row["metrics"]["em"] for row in completed) / len(completed)
                    if completed
                    else 0
                ),
                "f1": (
                    sum(row["metrics"]["f1"] for row in completed) / len(completed)
                    if completed
                    else 0
                ),
                "results": sorted(rows, key=lambda row: row["sequence"]),
                "scope": "diagnostic fixed-S/F chunked Build pilot; not formal freeze",
            }
            s.save(output / "summary.json", summary)
            if result["status"] == "failed":
                raise RuntimeError(
                    "Chunked pilot failed at training index "
                    + str(index)
                    + ": "
                    + result["error"]
                )
    finally:
        client.close()
    print(json.dumps({"output": str(output), **read(output / "summary.json")}, ensure_ascii=False))


def main():
    parser = ArgumentParser()
    parser.add_argument("--training", type=Path, default=TRAINING)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--indices", type=int, nargs="+", default=DEFAULT_INDICES)
    parser.add_argument("--resume-engineering-fix", action="store_true")
    parser.add_argument("--recompute", type=int, nargs="+", default=[])
    parser.add_argument("--agent-cache-tag")
    parser.add_argument("--pairwise-mode", choices=["on", "off"])
    parser.add_argument("--pairwise-threshold", type=float)
    parser.add_argument("--pairwise-max-candidates", type=int)
    parser.add_argument("--allow-seeded-cache", action="store_true")
    args = parser.parse_args()
    if len(set(args.indices)) != len(args.indices) or any(
        index < 1 or index > 35 for index in args.indices
    ):
        parser.error("indices must be unique training IDs in 1..35")
    run(
        args.output,
        args.training,
        args.indices,
        allow_engineering_update=args.resume_engineering_fix,
        recompute=args.recompute,
        agent_cache_tag=args.agent_cache_tag,
        pairwise_mode=args.pairwise_mode,
        pairwise_threshold=args.pairwise_threshold,
        pairwise_max_candidates=args.pairwise_max_candidates,
        allow_seeded_cache=args.allow_seeded_cache,
    )


if __name__ == "__main__":
    main()
