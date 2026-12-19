"""Compare joint and independent concepts on a fixed training-only R packet."""

import argparse
from pathlib import Path

from experiment_data_hybridqa_v1 import PREPARED, lines, read, role_environment, sha
from run_hybridqa_function_v6 import schema_logic

from fibo_hybridqa import joint_schema_v6 as joint
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient

# Manually declared table columns needed for the four development questions.
# Used only after generation. Citation is a necessary clue, not semantic proof.
CORE = {7: {1, 3}, 10: {1, 3}, 16: {0, 3}, 35: {0, 1}}


def load_tasks(control):
    files = read(PREPARED / "selection_manifest.json")["splits"]["train"]["file_hashes"]
    for name in ("questions.jsonl", "sources.jsonl"):
        if sha(PREPARED / "train" / name) != files[name]:
            raise ValueError("Changed training material")
    questions = lines(PREPARED / "train/questions.jsonl")
    sources = {x["context_id"]: x for x in lines(PREPARED / "train/sources.jsonl")}
    tasks = {}
    for n in CORE:
        q = questions[n - 1]
        data = read(control / "questions" / f"{n:03d}" / "requirements.json")
        req = data["requirements"]
        if (data["question_id"], data["context_id"], req["task_scope"]) != (
            q["id"],
            q["context_id"],
            q["question"],
        ):
            raise ValueError("Requirements do not match training task")
        tasks[n] = (sources[q["context_id"]], req)
    return tasks


def inspect(n, source, req, schema, route=None):
    columns = {c["id"]: c["column"] for c in source["table"]["cells"]}
    props = schema["data_properties"] + schema["object_properties"]
    cited = {ref["source_id"] for p in props for ref in p["evidence"]}
    covered = {columns[sid] for sid in cited if sid in columns}
    needed = CORE[n]
    result = {
        "core_columns": sorted(needed),
        "missing_columns": sorted(needed - covered),
        "all_columns_cited": sorted(covered),
    }
    if route:
        starts = {x[-1] for x in route["selectors"]}
        numeric = {p["id"] for p in schema["data_properties"] if p["datatype"] in ("integer", "decimal")}
        result.update(
            selector_count=len(route["selectors"]),
            output=route["output"],
            gaps=route["gaps"],
            numeric_terminals=sorted(starts & numeric),
        )
    return result


def run(control, out, mode):
    tasks = load_tasks(control)
    groups = [list(tasks)] if mode == "joint" else [[n] for n in tasks]
    env = role_environment("main")
    if read(control / "preview.json")["model"] != env["OPENAI_MODEL"]:
        raise ValueError("Model changed between generation stages")
    out.mkdir(parents=True, exist_ok=False)
    s.save(
        out / "manifest.json",
        {
            "groups": groups,
            "model": env["OPENAI_MODEL"],
            "code": sha(Path(joint.__file__)),
            "runner": sha(Path(__file__)),
            "inputs": {n: s.digest(pair) for n, pair in tasks.items()},
        },
    )
    report = {}
    client = ModelClient(env)
    try:
        for group in groups:
            folder = out / "-".join(map(str, group))
            try:
                d = joint.build(client, {i: tasks[i] for i in group}, folder)
            except s.ModelResponseValidationError as exc:
                report[folder.name] = {"failed": str(exc)[:500]}
                print(folder.name, "rejected", str(exc)[:250], flush=True)
                continue
            schema = d["schema"]
            report[folder.name] = {
                "logic": schema_logic(schema, folder),
                "classes": len(schema["classes"]),
                "properties": len(schema["object_properties"]) + len(schema["data_properties"]),
                "checks": {
                    r["task"]: inspect(r["task"], *tasks[r["task"]], schema, r) for r in d["routes"]
                },
            }
            print(folder.name, report[folder.name], flush=True)
    finally:
        client.close()
    s.save(out / "summary.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=["joint", "single"], required=True)
    args = parser.parse_args()
    run(args.control, args.output, args.mode)
