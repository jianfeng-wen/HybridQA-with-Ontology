"""Prepare the inference release and score routing, operands and source evidence separately."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from evaluate_frozen import write_jsonl
from evaluate_function_library import graph_with_reviewed_partitions
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.frozen_runtime import ROUTING_GUIDANCE, Runtime, model_signature, sha
from fibo_hybridqa.query_planner import PROMPT
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import PROMPT as CONSTRUCTION_PROMPT
from fibo_hybridqa.text_evidence import PROMPT as TEXT_PROMPT

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/"outputs/frozen_runtime"
RESOURCES = {"schema":"outputs/schema_hybrid_pilot/schema.json",
             "registry":"outputs/function_share_pilot/registry.json",
             "fibo_observations":"outputs/fibo_qa_pilot/observation_index.json",
             "fibo_ontology_index":"outputs/fibo_index_complete.json",
             "cases":"configs/frozen_runtime_cases.json"}


def prepare():
    OUT.mkdir(parents=True,exist_ok=True)
    profiles = read(ROOT/"configs/frozen_runtime_partitions.json")
    for name,profile in profiles.items():
        save(OUT/f"{name}_graph.json",graph_with_reviewed_partitions(profile))
    pins = [*RESOURCES.values(),"outputs/function_share_pilot/evaluation.json",
            "outputs/function_share_pilot/repair_replay.json","configs/frozen_runtime_partitions.json",
            "requirements-lock.txt","scripts/evaluate_frozen_runtime.py","scripts/evaluate_function_library.py",
            "outputs/frozen_runtime/fresh/sources.jsonl","outputs/frozen_runtime/fresh/profile.json",
            *[str(p.relative_to(ROOT)) for p in (ROOT/"src/fibo_hybridqa").glob("*.py")]]
    graphs = {
        "geographic":"outputs/frozen_runtime/geographic_graph.json",
        "markets":"outputs/frozen_runtime/markets_graph.json",
        "vessel":"outputs/frozen_runtime/fresh/graphs/4e9d2af55ada23d4/observations.json",
        "unknown":"outputs/ppe_repair/reported_only/observations.json",
        "maturity":"outputs/frozen_dev_numeric_revision/graphs/76fc2844bb431cba/observations.json",
        "cheese":"outputs/interpreted_graphs/development/78256e14c29fa388/observations.json"}
    pins.extend(graphs.values())
    for p in (OUT/"fresh/interpretation").glob("*/interpretation.json"):
        pins.append(p.relative_to(ROOT).as_posix())
    manifest = {"format_version":1,"version":"fibo-hybridqa-inference-v1",
                "model":dotenv_values(ROOT/".env")["OPENAI_MODEL"],
                "model_configuration_sha256":model_signature(dotenv_values(ROOT/".env")),
                "top_k":8,"resources":RESOURCES,"graphs":graphs,
                "files":{Path(p).as_posix():sha(ROOT/p) for p in pins},
                "prompts":{"construction":digest(CONSTRUCTION_PROMPT),"planner":digest(PROMPT+ROUTING_GUIDANCE),
                           "text":digest(TEXT_PROMPT)}}
    target = OUT/"release.json"
    if target.exists():
        if read(target) != manifest:
            raise ValueError("Release already exists; use a new version for changes")
    else:
        save(target,manifest)


def run():
    env = dotenv_values(ROOT/".env")
    runtime = Runtime(OUT/"release.json",env)
    cases = read(ROOT/runtime.manifest["resources"]["cases"])
    graphs = {k:read(ROOT/v) for k,v in runtime.manifest["graphs"].items()}
    source = {}
    for line in (OUT/"fresh/sources.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        source[row["context_id"]] = row
    client = ModelClient(env)

    def solve(case):
        graph = graphs[case["table"]]
        reply = runtime.answer(graph,case["question"],client)
        execution = reply["execution"] or {}
        answer = execution.get("answer")
        operands = execution.get("operands",[])
        if execution.get("route") == "registered_function":
            operands = [o for step in execution["steps"] for lookup in step.get("lookups",[])
                        for o in lookup["operands"]]
        rows = {o["cell_id"]:o for o in graph["observations"]}
        actual_cells = [item["cell_id"] for item in operands]
        args = actual_cells == case["cells"]
        if case["operation"] == "sum":
            args = sorted(actual_cells) == sorted(case["cells"])
        evidence_ok = args and all(any(e["source_id"] == rows[o["cell_id"]]["source_id"]
                                      and e["quote"] == rows[o["cell_id"]]["raw_value"]
                                      for e in o["evidence"]) for o in operands)
        if "paragraph" in case:
            expected = source[graph["context_id"]]["paragraphs"][int(case["paragraph"][1:])]
            selected = next((s["text_selection"]["selected"] for s in execution.get("steps",[])
                             if s.get("text_selection",{}).get("selected")),None)
            evidence_ok = evidence_ok and bool(selected and expected["id"]==selected["source_id"] and
                expected["text"][selected["start"]:selected["end"]]==selected["span"])
        if "failure" in case:
            correct = not answer and (reply["failure"] or {}).get("code")==case["failure"]
        elif "fraction" in case:
            n,d = map(Decimal,case["fraction"])
            correct = bool(answer and answer["kind"]=="numeric" and abs(Decimal(answer["value"])-n/d)<Decimal("1e-25"))
        elif "text" in case:
            correct = bool(answer and answer["kind"]=="text" and case["text"].casefold() in answer["value"].casefold())
        else:
            correct = bool(answer and answer["kind"]=="numeric" and Decimal(answer["value"])==Decimal(case["value"]))
        route_match = execution.get("route")==case["route"]
        operation = ((reply["plan"] or {}).get("query") or {}).get("operation")
        return {**reply,"case_id":case["id"],"table":case["table"],"reference":case,"route_match":route_match,
                "operation_match":operation==case["operation"],"argument_match":args,
                "answer_match":correct,"evidence_match":evidence_ok,"selected_cells":actual_cells,
                "accepted":route_match and operation==case["operation"] and correct and evidence_ok and
                           ("fibo_applied" not in case or case["fibo_applied"]==reply["used_fibo_index"])}
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            traces = list(pool.map(solve,cases))
    finally:
        client.close()
    write_jsonl(OUT/"traces.jsonl",traces)
    metrics = ("route_match","operation_match","argument_match","answer_match","evidence_match","accepted")
    report = {"release_id":runtime.release_id,"model":env["OPENAI_MODEL"],"cases":len(traces),
              "fresh_cases":sum(t["table"] in {"geographic","markets","vessel"} for t in traces),
              "counts":{k:sum(t[k] for t in traces) for k in metrics},
              "unmatched":[{"case_id":t["case_id"],"failure":t["failure"],
                            "failed_checks":[k for k in metrics if not t[k]]} for t in traces if not t["accepted"]]}
    save(OUT/"evaluation.json",report)
    print(json.dumps(report,indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage",choices=["freeze","run"])
    if parser.parse_args().stage == "freeze":
        prepare()
    else:
        run()

