"""Run the raw-source baseline and frozen graph arms, then score against test annotations."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import copy
import json
import sys

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.observation_retrieval import candidate_graph, rank
from fibo_hybridqa.schema_workflow import digest, parse
from fibo_hybridqa.semantic_linking import payload
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, OUT, RELEASE, ROOT, TEST, Runtime, read, save, sha, write_jsonl

DIRECT_PROMPT = """Answer the question using only the financial table and paragraphs in locations.
Return a JSON object with answer and citations. If no answer is supported, answer is null.
For a scalar numerical answer use {"kind":"numeric","value":"decimal string in base units"};
convert thousand/million/billion to full amounts, and percentages to ratios (12.5% is 0.125).
For year labels, names and textual spans use {"kind":"text","value":"exact span"}.
For a multi-span answer use {"kind":"list","value":["span one","span two"]}.
Each citation is {"location":"r0c0 or p0","quote":"verbatim supporting text"}.
Cite every cell or paragraph directly supporting the answer. Do not cite more than needed.
Use table and prose context to resolve scale, time, scope, and calculations.
Return only JSON."""


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def inputs():
    sample = read(OUT / "sample.json")
    sources = {r["context_id"]: compact(payload(r))[0] for r in read_lines(OUT / "sources.jsonl")}
    questions = {r["id"]: r["question"] for r in read_lines(OUT / "questions.jsonl")}
    if sha(TEST) != sample["dataset_sha256"]:
        raise ValueError("Test data changed since selection")
    return sample, sources, questions


def call_baseline(question, locations, client):
    raw, usage, finish = client.complete(DIRECT_PROMPT, {
        "question": question, "locations": {k: v["text"] for k, v in locations.items()}})
    if finish != "stop":
        return {"failure": {"stage": "direct_answer", "code": "incomplete_response"}, "usage": usage}
    response = parse(raw)
    answer = response["answer"]
    citations = response["citations"]
    if answer is not None and (not isinstance(answer, dict) or answer.get("kind") not in {"numeric", "text", "list"}
                               or "value" not in answer):
        raise ValueError("Invalid answer")
    if not isinstance(citations, list) or any(not isinstance(c, dict) for c in citations):
        raise ValueError("Invalid citations")
    return {"answer": answer, "citations": citations, "usage": usage,
            "failure": None if answer else {"stage": "direct_answer", "code": "abstention"}}


def graph_citations(execution, locations):
    found = {}
    by_id = {v["source_id"]: k for k, v in locations.items()}

    def add(source, quote):
        key = by_id.get(source, source)
        if isinstance(key, str) and isinstance(quote, str):
            found.setdefault((key, quote), {"location": key, "quote": quote})

    def operation(item):
        for operand in item.get("operands", []):
            source = operand["source_id"]
            for ev in operand.get("evidence", []):
                if ev["source_id"] == source:
                    add(source, ev["quote"])
        for step in item.get("steps", []):
            selection = (step.get("text_selection") or {}).get("selected")
            if selection:
                add(selection["source_id"], selection["span"])
            for link in step.get("text_evidence", []):
                add(link["evidence"]["source"], link["evidence"]["quote"])
            for key in ("decomposition", "partition"):
                for ev in (step.get(key) or {}).get("evidence", []):
                    add(ev["source_id"], ev["quote"])
            for lookup in step.get("lookups", []):
                operation(lookup)
            if isinstance(step.get("execution"), dict):
                operation(step["execution"])
    operation(execution)
    return list(found.values())


def run(kind):
    sample, sources, questions = inputs()
    env = dotenv_values(ENV)
    runtime = Runtime(RELEASE, env)
    if runtime.release_id != sample["release_id"]:
        raise ValueError("Release differs from selection")
    graphs, refs, reviewed = {}, {}, {}
    if kind != "direct":
        for row in read(OUT / "graphs/summary.json")["results"]:
            if row["status"] == "success":
                graphs[row["context_id"]] = read(OUT / "graphs" / row["folder"] / "observations.json")
    if kind == "controls":
        control = read(OUT / "control_audit.json")
        refs = control["references"]
        for cid, metadata in control["reviewed_graphs"].items():
            reviewed[cid] = read(OUT / metadata["file"])
            if digest(reviewed[cid]) != metadata["sha256"]:
                raise ValueError("Reviewed graph changed")
        if control["graph_sha256"] != {cid: digest(g) for cid, g in graphs.items()}:
            raise ValueError("Graph differs from audit")
    items = []
    for row in sample["questions"]:
        cid, probes = row["context_id"], row["probes"]
        if kind in {"direct", "frozen_auto"}:
            items.append((kind, row))
        if kind == "controls" and "fibo" in probes and cid in refs:
            items.extend((arm, row) for arm in ("top8_local", "top8_fibo"))
        if kind == "controls" and "relations" in probes and cid in reviewed:
            items.append(("reviewed_graph", row))
    local_runtime = copy(runtime)
    local_runtime.fibo_index = {}
    client = ModelClient(env)

    def execute(job):
        arm, row = job
        cid = row["context_id"]
        question, locations = questions[row["question_id"]], sources[cid]
        output = {**row, "arm": arm, "answer": None, "citations": [], "failure": None}
        try:
            if arm == "direct":
                return {**output, **call_baseline(question, locations, client)}
            graph = reviewed.get(cid) if arm == "reviewed_graph" else graphs.get(cid)
            if graph is None:
                return {**output, "failure": {"stage": "construction", "code": "graph_unavailable"}}
            runner = runtime
            if arm in {"top8_local", "top8_fibo"}:
                candidates = rank(graph, question, refs[cid] if arm == "top8_fibo" else None,
                                  runtime.manifest["top_k"], include_evidence=True)
                graph = candidate_graph(graph, candidates)
                output["ranking"] = candidates
                runner = local_runtime
            trace = runner.answer(graph, question, client)
            execution = trace["execution"] or {}
            return {**output, "trace": trace, "answer": execution.get("answer"),
                    "citations": graph_citations(execution, locations), "failure": trace["failure"]}
        except Exception as error:
            return {**output, "failure": {"stage": kind, "code": "execution_error",
                                         "error_type": type(error).__name__}}

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(execute, items))
    finally:
        client.close()
    write_jsonl(OUT / f"{kind}_predictions.jsonl", results)
    print(kind, len(results), Counter(r["failure"]["code"] for r in results if r["failure"]), flush=True)


if __name__ == "__main__":
    run(sys.argv[1])

