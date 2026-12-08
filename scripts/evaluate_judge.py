"""Diagnose the last FIBO validation and compare a bounded planning repair."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import write_jsonl
from evaluate_planner import jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.judge import judge, numeric_match
from fibo_hybridqa.observation_retrieval import candidate_graph
from fibo_hybridqa.query_planner import BASE_PROMPT, PROMPT, answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import compact

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/"outputs/fibo_qa_validation"
OUT = ROOT/"outputs/judge_pilot"


def score(result, trace):
    execution = result["execution"] or {}
    answer = execution.get("answer")
    kind = trace["reference_kind"]
    if not answer or answer["kind"] != kind:
        return False
    if kind == "numeric":
        return numeric_match(answer,trace["reference_answer"])
    if kind == "text":
        return trace["reference_answer"].casefold() in answer["value"].casefold()
    return sorted(answer["value"]) == sorted(trace["reference_answer"])


def main():
    traces = jsonl(SOURCE/"traces.jsonl")
    graphs = {row["context_id"]:read(SOURCE/"graphs"/row["folder"]/"observations.json")
              for row in read(SOURCE/"graphs/summary.json")["results"] if row["status"] == "success"}
    sources = {row["context_id"]:row for row in jsonl(SOURCE/"sources.jsonl")}
    locations = {cid:{v["source_id"]:v["text"] for v in compact(source)[0].values()}
                 for cid,source in sources.items()}
    verified = {(r["case_id"],r["arm"]):r["alternate_evidence"]
                for r in read(SOURCE/"failure_diagnostics.json")["items"] if r["alternate_evidence"]}
    diagnoses = [judge(t,graphs[t["context_id"]],verified.get((t["case_id"],t["arm"])),
                       source_locations=locations[t["context_id"]]) for t in traces]
    OUT.mkdir(parents=True,exist_ok=True)
    save(OUT/"diagnoses.json",{"items":[{k:v for k,v in item.items() if k != "replays"} for item in diagnoses],
                              "finding_counts":dict(Counter(f["code"] for item in diagnoses for f in item["findings"])),
                              "scope":"Rule-based diagnoses of the fixed prior evaluation, with counterfactual use of reference cells."})
    write_jsonl(OUT/"replays.jsonl",[
        {**replay,**{k:item[k] for k in ("case_id","arm","context_id")}}
        for item in diagnoses for replay in item["replays"]
    ])
    prompts = {"before":BASE_PROMPT,"after":PROMPT}
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)

    def solve(job):
        trace, version = job
        graph = candidate_graph(graphs[trace["context_id"]],trace["candidates"])
        result = answer_question(graph,trace["question"],client,planner_prompt=prompts[version])
        selected = [item["cell_id"] for item in (result["execution"] or {}).get("operands",[])]
        from_plan = ((result.get("plan") or {}).get("query") or {}).get("operation")
        return {**result,"case_id":trace["case_id"],"arm":trace["arm"],"version":version,
                "operation":from_plan,"selected_cells":selected,"reference_cells":trace["reference_cells"],
                "reference_answer":trace["reference_answer"],
                "answer_match":score(result,trace),
                "candidate_cells":[row["cell_id"] for row in trace["candidates"]]}

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(solve,[(t,version) for t in traces for version in prompts]))
    finally:
        client.close()
    write_jsonl(OUT/"repair_traces.jsonl",results)
    paired = []
    for before,after in zip(results[::2],results[1::2],strict=True):
        assert before["candidate_cells"] == after["candidate_cells"]
        paired.append({"case_id":before["case_id"],"arm":before["arm"],
                       **{v:{k:r[k] for k in ("operation","answer_match","selected_cells","failure")}
                          for v,r in (("before",before),("after",after))}})
    report = {"model":env["OPENAI_MODEL"],"prompt_sha256":{v:digest(p) for v,p in prompts.items()},
              "answer_matches":{v:sum(row["answer_match"] for row in results if row["version"]==v) for v in prompts},
              "runs_per_version":len(traces),
              "target":[p for p in paired if p["case_id"]=="intangible_life"],"paired":paired}
    save(OUT/"repair_comparison.json",report)
    print(json.dumps({k:report[k] for k in ("runs_per_version","answer_matches","target")},ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

