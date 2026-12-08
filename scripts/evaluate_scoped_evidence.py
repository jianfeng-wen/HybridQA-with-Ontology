"""Score definition extraction, graph-bound financial operations and a raw tool control."""
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from fibo_hybridqa.candidate.scoped_evidence import build_scope_links, execute_scoped
from fibo_hybridqa.candidate.scoped_evidence_react import run_scoped_evidence
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from prepare_formal_evaluation import ENV, digest, read, save, sha, write_jsonl
from prepare_scoped_evidence import CONFIG, OUT, RELEASE
from run_formal_evaluation import read_lines
from score_formal_evaluation import match

ARMS = ("v13", "scoped_graph", "same_evidence_raw")


def evaluate():
    frozen = OUT / "release.json"
    if frozen.exists():
        if read(frozen)["evidence_pilot"]["training_report_sha256"] != sha(OUT / "report.json"):
            raise ValueError("Training report differs from the frozen scope pilot")
        report = read(OUT / "report.json")
        if report["trace_sha256"] != sha(OUT / "traces.jsonl"):
            raise ValueError("Training trace differs from the frozen scope pilot")
        print(report["totals"], flush=True)
        return
    manifest = read(OUT / "manifest.json")
    config = read(CONFIG)
    sources = read_lines(OUT / "sources.jsonl")
    questions = read_lines(OUT / "questions.jsonl")
    if (sha(CONFIG) != manifest["config_sha256"] or digest(sources) != manifest["sources_digest"]
            or digest(questions) != manifest["questions_digest"] or sha(RELEASE) != manifest["baseline_release_sha256"]):
        raise ValueError("Locked evidence pilot differs")
    by_context = {s["context_id"]: s for s in sources}
    graphs = read(OUT / "graphs.json")
    expected = {case["id"]: case for table in config["train"] for case in table["cases"]}
    env = dotenv_values(ENV)
    baseline = ComponentReActRuntime(RELEASE, env)
    scoped = ScopedEvidenceRuntime(RELEASE, env)
    scope_index = {cid: build_scope_links(graph, by_context[cid]) for cid, graph in graphs.items()}
    freeze(OUT / "scope_links.json", scope_index)
    client = ModelClient(env)

    def solve(job):
        case, arm = job
        cid, q, key = case["context_id"], case["question"], case["id"]
        source, graph = by_context[cid], graphs[cid]
        target = expected[key]
        if arm == "v13":
            trace = baseline.answer_candidate(graph, source, q, client)
        elif arm == "scoped_graph":
            trace = scoped.answer_candidate(graph, source, q, client)
        else:
            trace = run_scoped_evidence(graph, source, q, client, raw=True)
        execution = trace["execution"] or {}
        events = trace["events"]
        hits = {h["location"] for e in events for h in e.get("observation", {}).get("hits", [])}
        citations = {e["location"] for e in execution.get("citations", [])}
        operands = execution.get("operand_cells") or [o["cell_id"] for o in execution.get("operands", [])]
        answer = execution.get("answer")
        conflict = target["kind"] == "conflict"
        guard_observed = any(
            (e.get("observation", {}).get("failure") or {}).get("code") == "incompatible_reporting_basis" for e in events
        )
        result = {"id": key, "arm": arm, "kind": target["kind"], "answer": answer,
                  "correct": answer is None if conflict else match(answer, {"answer": target["answer"], "scale": ""}),
                  "paragraph_retrieved": target["paragraph"] in hits,
                  "paragraph_cited": target["paragraph"] in citations,
                  "operands_match": set(target.get("operands", [])) == set(operands) if target.get("operands") else None,
                  "basis_guard_observed": guard_observed, "binding_id": execution.get("binding_id"),
                  "trace": trace}
        print(key, arm, result["correct"], result["paragraph_cited"], trace["failure"], flush=True)
        return result

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(solve, [(q, arm) for q in questions for arm in ARMS]))
    finally:
        client.close()
    write_jsonl(OUT / "traces.jsonl", results)
    question = next(x for x in questions if x["id"] == "mixed_reporting_basis")
    cid = question["context_id"]
    link, = [item for item in scope_index[cid] if item["basis"] == "recast"]
    guard = execute_scoped(graphs[cid], by_context[cid], scope_index[cid], {link["binding_id"]}, link["binding_id"],
                           "difference", ["r3c3", "r8c1"], question["question"])
    unseen = execute_scoped(graphs[cid], by_context[cid], scope_index[cid], set(), link["binding_id"],
                            "difference", ["r3c3", "r8c3"], question["question"])
    if guard["failure"]["code"] != "incompatible_reporting_basis" or unseen["failure"]["code"] != "reporting_basis_not_observed":
        raise ValueError("Scope boundary controls failed")
    report = {"cases": [{k: r[k] for k in r if k != "trace"} for r in results],
              "boundary_checks": {"mixed_basis": guard["failure"], "unobserved_basis": unseen["failure"]},
              "trace_sha256": sha(OUT / "traces.jsonl")}
    report["totals"] = {a: {
        "definitions_correct": sum(r["kind"] == "text" and r["correct"] for r in results if r["arm"] == a),
        "hybrid_correct_with_evidence": sum(r["kind"] == "hybrid" and r["correct"] and r["paragraph_cited"]
                                           and r["operands_match"] for r in results if r["arm"] == a),
        "conflict_declined": sum(r["kind"] == "conflict" and r["correct"] for r in results if r["arm"] == a),
    } for a in ARMS}
    save(OUT / "report.json", report)
    print(report["totals"], flush=True)


if __name__ == "__main__":
    evaluate()
