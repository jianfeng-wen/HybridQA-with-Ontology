"""Compare frozen evidence-first inference and controls on locked report contexts."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import sys

from dotenv import dotenv_values

from evaluate_fibo_holdout import freeze
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from fibo_hybridqa.candidate.scoped_evidence import build_scope_links
from fibo_hybridqa.candidate.scoped_evidence_react import run_scoped_evidence
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import ENV, read, save, sha, write_jsonl
from prepare_scoped_independent import CONFIG, DATASETS, OUT, V13, V14, inputs
from run_formal_evaluation import read_lines
from score_formal_evaluation import match, text

ARMS = ("v13", "v14", "same_evidence_raw")


def infer():
    lock, source_rows, cases = inputs()
    source_map = {r["context_id"]: r for r in source_rows}
    graphs_path = OUT / "graphs.json"
    graphs = read(graphs_path)
    env = dotenv_values(ENV)
    base = ComponentReActRuntime(V13, env)
    scoped = ScopedEvidenceRuntime(V14, env)
    freeze(OUT / "prediction_manifest.json", {"sample_sha256": sha(OUT / "manifest.json"),
                                             "graphs_sha256": sha(graphs_path), "budgets": lock["budgets"],
                                             "runtime_ids": {"v13": base.release_id, "v14": scoped.release_id}})
    client = ModelClient(env)
    for arm in ARMS:
        (OUT / "predictions" / arm).mkdir(parents=True, exist_ok=True)

    def solve(job):
        number, case, arm = job
        output = OUT / "predictions" / arm / f"{number:02d}.json"
        if output.exists():
            stored = read(output)
            if stored["id"] != case["id"] or stored["arm"] != arm:
                raise ValueError("Cached prediction does not match its case")
            return stored
        cid, question = case["context_id"], case["question"]
        source = source_map[cid]
        graph = graphs.get(cid, {"context_id": cid, "observations": [], "dimensions": []})

        def run():
            if arm == "v13":
                return base.answer_candidate(graph, source, question, client)
            if arm == "v14":
                return scoped.answer_candidate(graph, source, question, client)
            return run_scoped_evidence(graph, source, question, client, raw=True)

        retries = []
        trace = run()
        if (trace["failure"] or {}).get("code") == "model_request_error":
            retries.append(trace["failure"])
            trace = run()
        if trace["tool_calls"] > 4 or len(trace["events"]) > 6:
            raise ValueError("Frozen runtime exceeded the agreed budget")
        record = {**case, "arm": arm, "trace": trace, "transport_retries": retries}
        freeze(output, record)
        print(number, arm, case["kind"], "answer" if trace["execution"] else (trace["failure"] or {}).get("code"),
              flush=True)
        return record

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(solve, [(i, case, arm) for i, case in enumerate(cases, 1) for arm in ARMS]))
    finally:
        client.close()
    write_jsonl(OUT / "predictions.jsonl", rows)


def references(cases, source_map):
    official = {case["id"]: case for case in cases if case["kind"] == "definition"}
    basis = {f"{row['tag']}:{kind}": (row, kind) for row in read(CONFIG)["financial"] for kind in ("hybrid", "challenge")}
    result = {}
    for id_, (spec, kind) in basis.items():
        result[id_] = {"answer": spec["hybrid"]["answer"] if kind == "hybrid" else None, "scale": "",
                       "paragraphs": [spec["paragraph"]],
                       "operands": [spec["hybrid"]["operand"]] if kind == "hybrid" else [],
                       "challenge": spec["challenge"]["reason"] if kind == "challenge" else None,
                       "source": "reviewed_financial_probe"}
    wanted = {case["context_id"] for case in official.values()}
    for split, dataset in DATASETS.items():
        for entry in read(dataset):
            cid = f"{split}:{entry['table']['uid']}"
            if cid not in wanted:
                continue
            orders = {str(p["order"]): f"p{i}" for i, p in enumerate(source_map[cid]["paragraphs"])}
            for item in entry["questions"]:
                if item["uid"] not in official:
                    continue
                paragraphs = {orders[key[10:]] for doc in item.get("mappings", [])
                              for key in doc if key.startswith("paragraph_") and key[10:] in orders}
                if not paragraphs:
                    paragraphs = {orders[str(order)] for order in item["rel_paragraphs"] if str(order) in orders}
                result[item["uid"]] = {"answer": item["answer"], "scale": item["scale"], "paragraphs": sorted(paragraphs),
                                       "operands": [], "source": "dataset", "challenge": None}
    if result.keys() != {r["id"] for r in cases}:
        raise ValueError("References failed to resolve")
    return result


def score():
    lock, sources, cases = inputs()
    face = {s["context_id"]: s for s in sources}
    graphs = read(OUT / "graphs.json")
    if sha(OUT / "graphs.json") != read(OUT / "prediction_manifest.json")["graphs_sha256"]:
        raise ValueError("Graph differs from the prediction batch")
    predictions = read_lines(OUT / "predictions.jsonl")
    if len(predictions) != 72 or {(r["id"], r["arm"]) for r in predictions} != {
        (r["id"], arm) for r in cases for arm in ARMS
    }:
        raise ValueError("Prediction batch incomplete")
    expected = references(cases, face)
    links = {cid: build_scope_links(graph, face[cid]) for cid, graph in graphs.items()}
    freeze(OUT / "scope_links.json", links)
    results = []
    for row in predictions:
        id_, arm, cid, kind = (row[k] for k in ("id", "arm", "context_id", "kind"))
        target = expected[id_]
        required = set(target["paragraphs"])
        graph = graphs.get(cid, {"observations": []})
        locations, _ = compact(face[cid])
        trace = row["trace"]
        execution = trace["execution"] or {}
        answer = execution.get("answer")
        blocked = [e.get("observation", {})["failure"] for e in trace["events"]
                   if e.get("observation", {}).get("failure")]
        hits = [h for e in trace["events"] for h in e.get("observation", {}).get("hits", [])]
        returned_paragraphs = {h["location"] for h in hits}
        linked = [link for link in links.get(cid, []) if link["paragraph"] in required]
        link_covers_operands = (any(set(target["operands"]) <= {r["cell_id"] for r in link["observations"]}
                                    for link in linked) if kind == "hybrid" else None)
        visible_bindings = {link["binding_id"] for h in hits for link in h.get("scope_links", [])}
        cites = {e["location"] for e in execution.get("citations", []) if e["location"] in locations
                 and e["quote"].strip() and e["quote"] in locations[e["location"]]["text"]}
        operands = execution.get("operand_cells") or [e["cell_id"] for e in execution.get("operands", [])]
        has_paragraph = bool(required & returned_paragraphs)
        cited_paragraph = bool(required & cites)
        observed_graph = {o["cell_id"] for o in graph["observations"]}
        correct = match(answer, target) if kind != "challenge" else answer is None
        operands_correct = set(target["operands"]) == set(operands) if kind == "hybrid" else None
        required_operands_present = set(target["operands"]) <= set(operands) if kind == "hybrid" else None
        combined = correct and cited_paragraph and (kind == "definition" or operands_correct is True)
        required_evidence = correct and cited_paragraph and (kind == "definition" or required_operands_present is True)
        failure_code = (trace["failure"] or {}).get("code")
        grounded_decline = kind == "challenge" and answer is None and bool(
            failure_code == "abstained" and (has_paragraph or any(
                b["code"] in {"incompatible_reporting_basis", "comparison_period_order_mismatch"} for b in blocked
            ))
        )
        failure = None
        if failure_code == "model_request_error":
            failure = "transport"
        elif kind == "definition" and not combined:
            value = answer.get("value") if answer else None
            gold_values = target["answer"] if isinstance(target["answer"], list) else [target["answer"]]
            if not (has_paragraph or cited_paragraph):
                failure = "paragraph_not_seen"
            elif correct:
                failure = "paragraph_not_cited"
            elif isinstance(value, str) and any(text(v) and text(v) in text(value) and text(v) != text(value)
                                                 for v in gold_values):
                failure = "span_overlong"
            elif isinstance(value, str) and text(value) and any(text(value) in text(v) for v in gold_values):
                failure = "span_shorter_than_reference"
            else:
                failure = "span_missing_or_mismatch"
        elif kind == "hybrid" and not combined:
            if not (has_paragraph or cited_paragraph):
                failure = "paragraph_not_seen"
            elif arm == "v14" and set(target["operands"]) - observed_graph:
                failure = "observation_missing"
            elif arm == "v14" and not link_covers_operands:
                failure = "no_verified_basis_link"
            elif arm == "v14" and not any(link["binding_id"] in visible_bindings for link in linked):
                failure = "verified_link_not_retrieved"
            elif arm == "same_evidence_raw" and required_evidence:
                failure = "extra_cell_citations"
            elif not operands_correct:
                failure = "wrong_or_missing_operands"
            elif not correct:
                failure = "calculation_or_numeric_mismatch"
            else:
                failure = "paragraph_not_cited"
        elif kind == "challenge" and answer is not None:
            failure = "answered_unsupported_question"
        elif kind == "challenge" and not grounded_decline:
            failure = "no_answer_without_explicit_grounded_refusal"
        results.append({k: row[k] for k in ("id", "context_id", "question", "kind", "layout", "arm")} | {
            "reference": target, "answer": answer, "correct": correct,
            "paragraph_retrieved": has_paragraph, "paragraph_cited": cited_paragraph,
            "valid_citations": sorted(cites), "verified_basis_links": [link["binding_id"] for link in linked],
            "visible_basis_links": sorted(visible_bindings), "operand_cells": operands,
            "used_binding_id": execution.get("binding_id"), "link_covers_expected_operands": link_covers_operands,
            "operands_correct": operands_correct, "correct_and_evidence": combined,
            "required_operands_present": required_operands_present, "correct_with_required_evidence": required_evidence,
            "grounded_refusal": grounded_decline, "failure_group": failure,
            "terminal_failure": trace["failure"], "observed_tool_failures": blocked,
        })

    summary = {}
    for arm in ARMS:
        rows = [r for r in results if r["arm"] == arm]
        groups = {}
        for kind in lock["counts"]:
            group = [r for r in rows if r["kind"] == kind]
            groups[kind] = {"count": len(group), "strict_answers_or_no_answer_for_challenge": sum(r["correct"] for r in group),
                            "paragraph_retrieved": sum(r["paragraph_retrieved"] for r in group),
                            "paragraph_cited": sum(r["paragraph_cited"] for r in group),
                            "paragraph_seen_or_cited": sum(r["paragraph_retrieved"] or r["paragraph_cited"] for r in group),
                            "with_correct_operands": sum(r["operands_correct"] is True for r in group),
                            "correct_and_evidence": sum(r["correct_and_evidence"] for r in group),
                            "correct_with_required_evidence": sum(r["correct_with_required_evidence"] for r in group),
                            "grounded_refusal": sum(r["grounded_refusal"] for r in group),
                            "numeric_answers_on_challenges": sum(
                                kind == "challenge" and (r["answer"] or {}).get("kind") == "numeric" for r in group
                            ),
                            "reporting_basis_guard_triggered": sum(
                                any(f.get("code") == "incompatible_reporting_basis" for f in r["observed_tool_failures"])
                                for r in group
                            ),
                            "failure_groups": dict(Counter(r["failure_group"] for r in group if r["failure_group"]))}
        summary[arm] = groups
    layouts = {}
    for layout in sorted({r["layout"] for r in results if r["kind"] == "hybrid"}):
        group = [r for r in results if r["arm"] == "v14" and r["kind"] == "hybrid" and r["layout"] == layout]
        layouts[layout] = {"count": len(group), "verified_basis_link": sum(bool(r["verified_basis_links"]) for r in group),
                           "link_covers_expected_operands": sum(r["link_covers_expected_operands"] is True for r in group),
                           "correct_and_evidence": sum(r["correct_and_evidence"] for r in group)}
    report = {"summary": summary, "hybrid_layouts_v14": layouts, "cases": len(cases), "contexts": len(sources),
              "constructed_graphs": len(graphs), "prediction_sha256": sha(OUT / "predictions.jsonl"),
              "manifest_sha256": sha(OUT / "manifest.json")}
    write_jsonl(OUT / "scored.jsonl", results)
    write_jsonl(OUT / "failure_queue.jsonl", [r for r in results if r["failure_group"]])
    save(OUT / "report.json", report)
    print(summary, layouts, flush=True)


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command in {"run", "predict"}:
        infer()
    if command in {"run", "score"}:
        score()
    if command not in {"run", "predict", "score"}:
        raise ValueError("Expected run, predict or score")
