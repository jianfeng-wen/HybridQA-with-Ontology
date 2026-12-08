"""Rerun the numeric baseline cohort and measure linked text QA on fixed new questions."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import evidence, paths, score, sha, table_view, write_jsonl
from evaluate_planner import jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.query_planner import PROMPT as PLANNER_PROMPT, answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.text_evidence import PROMPT as SPAN_PROMPT, linked_candidates

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/text_qa_revision"
BASE = ROOT / "outputs/frozen_dev_numeric_revision"
KNOWN = {"d7ce6b7c","8146c032","4be47a3f"}


def inputs(cases, directory):
    context_ids = {case["context_id"] for case in cases}
    corpus, questions, gold = {}, {}, {}
    for row in read(paths()[0]):
        if "dev:" + row["table"]["uid"] in context_ids:
            source, qs, refs = adapt_context(row,"dev")
            corpus[source["context_id"]] = source
            questions.update({q["id"]:q["question"] for q in qs})
            gold.update({q["id"]:q["annotations"] for q in refs})
    index = read(directory/"graphs/summary.json")["results"]
    graphs = {r["context_id"]:read(directory/"graphs"/r["folder"]/"observations.json")
              for r in index if r["status"] == "success"}
    return corpus, questions, gold, graphs


def evaluate(stage):
    fresh = stage == "fresh"
    directory = OUT/"fresh" if fresh else BASE
    file = directory/("sample.json" if fresh else "frozen_sample.json")
    manifest = read(file)
    if sha(paths()[0]) != manifest.get("dataset_sha256",manifest.get("dev_sha256")):
        raise ValueError("Dataset checksum changed since selecting cases")
    cases = manifest["questions"]
    if stage == "known":
        cases = [c for c in cases if c["question_id"].split(":")[1][:8] in KNOWN]
    corpus, questions, gold, graphs = inputs(cases,directory)
    arms = ("table","table_text") if stage == "regression" else ("table_text",)
    variants = {"table_text":graphs,"table":{cid:table_view(g) for cid,g in graphs.items()}}
    jobs = [(case,arm) for case in cases for arm in arms]
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)

    def solve(job):
        case, arm = job
        text = questions[case["question_id"]]
        graph = variants[arm].get(case["context_id"])
        if graph is None or not graph["observations"]:
            return {"question":text,"plan":None,"execution":None,"failure":{
                "stage":"construction","code":"graph_unavailable" if graph is None else "graph_empty"}}
        return answer_question(graph,text,client)

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            predictions = list(pool.map(solve,jobs))
    finally:
        client.close()
    previous = {}
    if not fresh:
        for arm in arms:
            previous[arm] = {r["question_id"]:r for r in jsonl(BASE/f"{arm}_traces.jsonl")}
    traces = []
    for (case,arm), result in zip(jobs,predictions,strict=True):
        cid, qid = case["context_id"], case["question_id"]
        annotation = gold[qid]
        graph = variants[arm].get(cid,{})
        source = corpus[cid]
        paragraphs = {p["id"]:p["text"] for p in source["paragraphs"]}
        orders = {str(p) for p in annotation["rel_paragraphs"]}
        reference = {p["id"] for p in source["paragraphs"] if str(p["order"]) in orders}
        linked = {c["source_id"] for row in graph.get("observations",[]) for c in linked_candidates(row)}
        execution = result["execution"] or {}
        cells, used_paragraphs = evidence(execution,source)
        selection = next((s["text_selection"] for s in execution.get("steps",[]) if "text_selection" in s),None)
        anchor_candidates = {c["source_id"] for c in (selection or {}).get("candidates",[])}
        selected = (selection or {}).get("selected")
        source_exact = None
        if selected:
            source_exact = paragraphs.get(selected["source_id"],"")[selected["start"]:selected["end"]] == selected["span"]
            assert source_exact, "Text answer offsets disagree with original source"
        answer = execution.get("answer")
        hit = score(answer,annotation)
        prior = previous.get(arm,{}).get(qid)
        paragraph_hit = bool(reference & set(used_paragraphs)) if reference else None
        if reference and arm == "table_text" and not (reference & linked):
            diagnostic = "reference_not_directly_linked" if graph else "graph_unavailable"
        elif selection and reference and not (reference & anchor_candidates):
            diagnostic = "reference_outside_selected_anchor"
        elif selection and not paragraph_hit:
            diagnostic = "paragraph_selection_or_abstention"
        elif selected and not hit:
            diagnostic = "span_mismatch"
        else:
            diagnostic = (result["failure"] or {}).get("stage") if not hit else None
        traces.append({**case,**result,"arm":arm,"used_table_cells":cells,"used_paragraphs":used_paragraphs,
                       "gold_paragraphs":sorted(reference),"graph_candidate_hit":bool(reference & linked) if reference else None,
                       "anchor_candidate_hit":bool(reference & anchor_candidates) if selection and reference else None,
                       "paragraph_hit":paragraph_hit,"span_source_exact":source_exact,
                       "gold_answer":annotation["answer"],"gold_scale":annotation["scale"],"answer_match":hit,
                       "baseline_match":prior["answer_match"] if prior else None,
                       "baseline_paragraph_hit":prior["paragraph_hit"] if prior else None,"diagnostic":diagnostic})
    summaries = {}
    for arm in arms:
        rows = [r for r in traces if r["arm"]==arm]
        summaries[arm] = {"questions":len(rows),"answer_match":sum(r["answer_match"] for r in rows),
                          "baseline_match":sum(r["baseline_match"] is True for r in rows) if not fresh else None,
                          "paragraph_eligible":sum(r["paragraph_hit"] is not None for r in rows),
                          "graph_candidate_hit":sum(r["graph_candidate_hit"] is True for r in rows),
                          "anchor_candidate_hit":sum(r["anchor_candidate_hit"] is True for r in rows),
                          "paragraph_hit":sum(r["paragraph_hit"] is True for r in rows),
                          "source_verified_spans":sum(r["span_source_exact"] is True for r in rows),
                          "diagnostics":dict(Counter(r["diagnostic"] for r in rows if r["diagnostic"]))}
    output = {"stage":stage,"sample_sha256":sha(file),"model":env.get("OPENAI_MODEL"),
              "planner_prompt_sha256":digest(PLANNER_PROMPT),"span_prompt_sha256":digest(SPAN_PROMPT),
              "arms":summaries}
    OUT.mkdir(parents=True,exist_ok=True)
    write_jsonl(OUT/f"{stage}_traces.jsonl",traces)
    save(OUT/f"{stage}_evaluation.json",output)
    print(json.dumps(output,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage",choices=["known","regression","fresh"])
    evaluate(parser.parse_args().stage)

