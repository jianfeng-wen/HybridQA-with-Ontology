"""Preview training requirements without judge, gold or evaluation data."""

import argparse
import json
from pathlib import Path

import httpx
from experiment_data_hybridqa_v1 import PREPARED, lines, read, role_environment, sha
from run_hybridqa_function_v6 import (
    PROMPTS,
    TASK_DESCRIPTION,
    draft_schema,
    policy,
    schema_logic,
)

from fibo_hybridqa import domain_requirements_v6 as domain
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.requirements_v6 import analyze


class LocalClient:
    protocol = "ollama-structured-v1"

    def __init__(self):
        self.env = {"OPENAI_MODEL": "qwen2.5:7b", "LLM_MAX_TOKENS": "3000"}

    def complete(self, prompt, payload):
        data = payload.copy()
        schema = data.pop("output_schema")
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
        ]
        response = (
            httpx.post(
                "http://127.0.0.1:11434/api/chat",
                json={
                    "model": self.env["OPENAI_MODEL"],
                    "messages": messages,
                    "format": schema,
                    "stream": False,
                    "options": {"temperature": 0, "seed": 42, "num_ctx": 16384, "num_predict": 3000},
                },
                trust_env=False,
                timeout=240,
            )
            .raise_for_status()
            .json()
        )
        tokens = response["prompt_eval_count"]
        if tokens >= 16380 or tokens + response["eval_count"] >= 16384:
            raise ValueError("Local context exhausted")
        return (
            response["message"]["content"],
            {"input_tokens": tokens, "output_tokens": response["eval_count"]},
            response["done_reason"],
        )


def preview_draft(client, output, n, q, source, requirements, task):
    """Independent cold start diagnostic only. Never install a preview as the live kernel."""
    folder = output / "questions" / f"{n:03d}" / "draft_preview"
    material = s.source_material(source)
    previous = policy.Schema().model_dump()
    draft, key = draft_schema(
        client,
        (PROMPTS / "draft.md").read_text(encoding="utf-8"),
        q["question"],
        source,
        requirements,
        previous,
        None,
        material,
        output / "cache",
        {"domain_spec": task["domain_spec"]},
    )
    schema = policy.patch_schema(previous, draft["schema_patch"], material)
    s.save(folder / "proposal.json", {"request_key": key, "draft": draft})
    s.save(folder / "schema.json", schema)
    return {
        "logical_ok": schema_logic(schema, folder),
        "numeric_bindings": domain.numeric_bindings(requirements, schema, draft["coverage"]),
        "elements": {k: len(v) for k, v in schema.items()},
        "coverage": domain.coverage_report(requirements, schema, draft["coverage"])["counts"],
    }


def run(output, indices, size, probes, draft_indices=(), *, api=False):
    if output.resolve().is_relative_to(PREPARED.resolve()):
        raise ValueError("Use a separate output directory")
    groups = domain.batches(indices, size)
    if not set(probes) <= set(indices) or len(probes) != len(set(probes)):
        raise ValueError("Probe training members only, once per task")
    if not set(draft_indices) <= set(probes) or len(set(draft_indices)) != len(draft_indices):
        raise ValueError("Draft previews require a corresponding local probe")
    files = read(PREPARED / "selection_manifest.json")["splits"]["train"]["file_hashes"]
    for name in ("questions.jsonl", "sources.jsonl"):
        if sha(PREPARED / "train" / name) != files[name]:
            raise ValueError("Changed training material")
    sources = {x["context_id"]: x for x in lines(PREPARED / "train/sources.jsonl")}
    questions = lines(PREPARED / "train/questions.jsonl")
    output.mkdir(parents=True, exist_ok=False)
    client = ModelClient(role_environment("main")) if api else LocalClient()
    try:
        return preview(client, output, groups, probes, draft_indices, sources, questions)
    finally:
        if api:
            client.close()


def preview(client, output, groups, probes, draft_indices, sources, questions):
    prompt = (PROMPTS / "domain_requirements.md").read_text(encoding="utf-8")
    s.save(
        output / "preview.json",
        {
            "batches": groups,
            "probes": probes,
            "draft_indices": list(draft_indices),
            "model": client.env["OPENAI_MODEL"],
            "protocol": client.protocol,
            "domain_prompt": s.digest(prompt),
            "training": False,
        },
    )
    tasks = domain.prepare(client, prompt, output, sources, questions, groups)
    print("Domain tasks", len(tasks), flush=True)
    rejected = {}
    drafts = {}
    for n in probes:
        q = questions[n - 1]
        try:
            req, key = analyze(
                client,
                (PROMPTS / "requirements.md").read_text(encoding="utf-8"),
                TASK_DESCRIPTION,
                q["question"],
                sources[q["context_id"]],
                output / "cache",
                domain_spec=tasks[n]["domain_spec"],
            )
        except s.ModelResponseValidationError as exc:
            rejected[n] = str(exc)[:500]
            print("Rejected task", n, flush=True)
            continue
        print("Validated task", n, flush=True)
        s.save(
            output / "questions" / f"{n:03d}" / "requirements.json",
            {
                "question_id": q["id"],
                "context_id": q["context_id"],
                "request_key": key,
                "requirements": req,
            },
        )
    for n in draft_indices:
        if n in rejected:
            drafts[n] = {"skipped": "requirements_rejected"}
            continue
        q = questions[n - 1]
        req = read(output / "questions" / f"{n:03d}" / "requirements.json")["requirements"]
        try:
            drafts[n] = preview_draft(client, output, n, q, sources[q["context_id"]], req, tasks[n])
        except s.ModelResponseValidationError as exc:
            drafts[n] = {"rejected": str(exc)[:500]}
    if tasks != domain.prepare(client, prompt, output, sources, questions, groups):
        raise ValueError("Non-reproducible batch resume")
    requests = [read(p) for p in (output / "cache").rglob("*.json")]
    result = {
        "tasks": len(tasks),
        "batches": len(groups),
        "local_probes": probes,
        "drafts": drafts,
        "excluded_shared": {
            t["batch"]: t["excluded_shared"] for t in tasks.values() if t["excluded_shared"]
        },
        "excluded_guidance": {
            n: t["domain_spec"]["excluded_reason"]
            for n, t in tasks.items()
            if t["domain_spec"]["excluded_reason"]
        },
        "rejected": rejected,
        "resume_equal": True,
        "model_requests": len(requests),
        "attempts": sum(len(r["attempts"]) for r in requests),
    }
    s.save(output / "summary.json", result)
    print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--api", action="store_true", help="Use the main model in .env without local fallback"
    )
    parser.add_argument("--indices", nargs="+", type=int, default=list(range(1, 36)))
    parser.add_argument("--requirements-batch-size", type=int, default=7)
    parser.add_argument("--probe-indices", nargs="+", type=int, default=[])
    parser.add_argument("--draft-indices", nargs="+", type=int, default=[])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(
        args.output,
        args.indices,
        args.requirements_batch_size,
        args.probe_indices,
        args.draft_indices,
        api=args.api,
    )
