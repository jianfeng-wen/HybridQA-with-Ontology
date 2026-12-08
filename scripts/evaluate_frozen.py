"""Freeze a small TAT-QA dev cohort and evaluate the contribution of text evidence."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import random
import re

from dotenv import dotenv_values
import yaml

from evaluate_planner import jsonl
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.query_planner import answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import build, interpret

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/frozen_dev"
CONFIG = ROOT / "configs/default.yaml"
SCHEMA = ROOT / "outputs/schema_hybrid_pilot/schema.json"
STRATA = ("table_arithmetic", "table_text_body", "table_text_footnote")
FOOTNOTE = re.compile(r"^\s*(?:notes?\s*[:.]|\(\s*[a-z0-9]+\s*\)\s+|\d+[.)]?\s+(?=[A-Za-z]))", re.I)
SEED = 42


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paths():
    dataset = Path(yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["paths"]["tatqa"])
    return dataset / "tatqa_dataset_dev.json", dataset / "tatqa_dataset_train.json"


def fingerprints():
    files = list((ROOT / "src/fibo_hybridqa").rglob("*.py")) + [CONFIG, SCHEMA, Path(__file__), ROOT/"requirements-lock.txt"]
    return {p.relative_to(ROOT).as_posix():sha(p) for p in sorted(files)}


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def freeze():
    dev, train = paths()
    rows = read(dev)
    training = read(train)
    train_ids = {row["table"]["uid"] for row in training}
    train_tables = {digest(row["table"]["table"]) for row in training}
    rng = random.Random(SEED)
    rng.shuffle(rows)
    eligible = {}
    selected = []
    chosen_contexts = set()
    for stratum in STRATA:
        eligible[stratum] = 0
        chosen = 0
        for row in rows:
            uid = row["table"]["uid"]
            if uid in train_ids or digest(row["table"]["table"]) in train_tables:
                continue
            footnotes = {str(p["order"]) for p in row["paragraphs"] if FOOTNOTE.match(p["text"])}
            candidates = []
            for q in row["questions"]:
                if stratum == "table_arithmetic":
                    match = q["answer_from"] == "table" and q["answer_type"] == "arithmetic"
                else:
                    paragraph_orders = {str(i) for i in q["rel_paragraphs"]}
                    match = (q["answer_from"] == "table-text" and q["answer_type"] in {"span","arithmetic","count"}
                             and bool(paragraph_orders) and bool(paragraph_orders & footnotes) == (stratum == "table_text_footnote"))
                if match:
                    candidates.append(q)
            if not candidates:
                continue
            eligible[stratum] += 1
            if chosen == 3 or uid in chosen_contexts:
                continue
            chosen_contexts.add(uid)
            chosen += 1
            selected.extend({"question_id":f"dev:{q['uid']}","context_id":f"dev:{uid}","stratum":stratum}
                            for q in sorted(candidates, key=lambda q:q["order"])[:3])
        if chosen != 3:
            raise ValueError(f"Insufficient distinct contexts for {stratum}")
    assert len({q["question_id"] for q in selected}) == len(selected)
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "frozen_sample.json").open("x", encoding="utf-8") as stream:
        json.dump({"dataset_split":"dev","seed":SEED,"dev_sha256":sha(dev),"train_sha256":sha(train),
                   "code_sha256":fingerprints(),"eligible_contexts":eligible,
                   "sampling":"3 distinct contexts per stratum; first up to 3 eligible questions per context by source order. "
                              "Context order shuffled with seed 42; training UIDs and exact table duplicates excluded.",
                   "score_policy":"single answer exact match after lowercasing whitespace-normalized text or numeric scale "
                                  "normalization; percent tolerance 0.00005; failures count as unmatched. No official EM/F1. "
                                  "Paragraph coverage checks explicitly used references only; no gold table coordinates.",
                   "questions":selected},stream,ensure_ascii=False,indent=2)
    print(Counter(q["stratum"] for q in selected))


def prepare(manifest):
    dev, train = paths()
    if sha(dev) != manifest["dev_sha256"] or sha(train) != manifest["train_sha256"] or fingerprints() != manifest["code_sha256"]:
        raise ValueError("Inputs or code differ from the frozen manifest")
    chosen = {q["context_id"] for q in manifest["questions"]}
    sources, questions, gold = {}, {}, {}
    for row in read(dev):
        cid = "dev:" + row["table"]["uid"]
        if cid in chosen:
            source, question_records, supervision = adapt_context(row,"dev")
            sources[cid] = source
            questions.update({q["id"]:q for q in question_records})
            gold.update({g["id"]:g["annotations"] for g in supervision})
    return sources, questions, gold


def table_view(graph):
    return {**graph,"decompositions":[],"observations":[
        {**row,"text_links":[],"evidence":[e for e in row["evidence"] if ":cell:" in e["source_id"]]}
        for row in graph["observations"] if row.get("source_type","table_cell") == "table_cell"
    ]}


NUMBER = re.compile(r"^\s*([$€£]?)\s*(\(?[+\-−]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\)?)\s*(%|thousand|million|billion)?\s*$",re.I)
FACTORS = {"":Decimal(1),"percent":Decimal("0.01"),"%":Decimal("0.01"),
           "thousand":Decimal(1000),"million":Decimal(1000000),"billion":Decimal(1000000000)}


def score(answer, annotations):
    canonical = annotations["answer"]
    if isinstance(canonical,list) and len(canonical) == 1:
        canonical = canonical[0]
    match = NUMBER.fullmatch(str(canonical))
    if match:
        _, value, suffix = match.groups()
        scale = annotations["scale"] or (suffix or "").lower()
        if scale in FACTORS:
            value = value.replace(",","").replace("−","-").replace(" ","")
            if value.startswith("(") and value.endswith(")"):
                value = "-" + value[1:-1]
            try:
                expected = Decimal(value) * FACTORS[scale]
            except InvalidOperation:
                return False
            return bool(answer and answer["kind"] == "numeric" and
                        abs(Decimal(answer["value"]) - expected) <=
                        (Decimal("0.00005") if scale in {"percent","%"} else Decimal(0)))
    normalize = lambda value: " ".join(str(value).split()).casefold().strip(".")
    return bool(answer and answer["kind"] == "text" and normalize(answer["value"]) == normalize(canonical))


def evidence(execution, source):
    operands = execution.get("operands", [])
    cells = {o["source_id"] for o in operands if o.get("source_type","table_cell") == "table_cell"}
    paragraphs = {o["source_id"] for o in operands if o.get("source_type") == "paragraph"}
    for step in execution.get("steps", []):
        paragraphs.update(e["source_id"] for e in step.get("decomposition", {}).get("evidence", [])
                          if ":paragraph:" in e["source_id"])
        for link in step.get("text_evidence", []):
            location = link["evidence"]["source"]
            if re.fullmatch(r"p\d+",location):
                pos = int(location[1:])
                if pos < len(source["paragraphs"]):
                    paragraphs.add(source["paragraphs"][pos]["id"])
    return sorted(cells), sorted(paragraphs)


def run():
    manifest = read(OUT / "frozen_sample.json")
    sources, questions, gold = prepare(manifest)
    source_file = OUT / "sources.jsonl"
    profile = OUT / "construction_profile.json"
    write_jsonl(source_file,sources.values())
    save(profile,{"evaluation":list(sources)})
    interpretation = OUT / "interpretation"
    graph_dir = OUT / "graphs"
    env_path = ROOT / ".env"
    env = dotenv_values(env_path)
    interpret(source_file,profile,"evaluation",interpretation,env_path)
    reports = build(interpretation,SCHEMA,graph_dir)
    full_graphs = {r["context_id"]:read(graph_dir/r["folder"]/"observations.json")
                   for r in reports if r["status"] == "success"}
    variants = {"table":{cid:table_view(g) for cid,g in full_graphs.items()},
                "table_text":full_graphs}
    client = ModelClient(env)
    items = [(case, arm) for case in manifest["questions"] for arm in variants]

    def execute_case(item):
        case, arm = item
        graph = variants[arm].get(case["context_id"])
        question = questions[case["question_id"]]["question"]
        if not graph or not graph["observations"]:
            return {"question":question,"plan":None,"execution":None,"failure":{
                "stage":"construction","code":"graph_unavailable" if graph is None else "graph_empty"}}
        return answer_question(graph,question,client)

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            runs = list(pool.map(execute_case, items))
    finally:
        client.close()
    summaries = {}
    paired = defaultdict(dict)
    for arm in variants:
        traces = []
        for (case, mode), result in zip(items,runs,strict=True):
            if mode != arm:
                continue
            cid, qid = case["context_id"], case["question_id"]
            annotation = gold[qid]
            execution = result["execution"] or {}
            answer = execution.get("answer")
            cells, paragraphs = evidence(execution,sources[cid])
            orders = {str(order) for order in annotation["rel_paragraphs"]}
            refs = {p["id"] for p in sources[cid]["paragraphs"] if str(p["order"]) in orders}
            graph = variants[arm].get(cid, {})
            has_paragraph_amount = any(o.get("source_type")=="paragraph" for o in graph.get("observations",[]))
            has_text_links = any(o["text_links"] for o in graph.get("observations",[]))
            hit = score(answer,annotation)
            trace = {**case,**result,"arm":arm,"used_table_cells":cells,"used_paragraphs":paragraphs,
                     "gold_paragraphs":sorted(refs),"paragraph_hit":bool(refs & set(paragraphs)) if refs else None,
                     "paragraph_all":refs <= set(paragraphs) if refs else None,
                     "graph_has_paragraph_amount":has_paragraph_amount,"graph_has_text_links":has_text_links,
                     "gold_answer":annotation["answer"],"gold_scale":annotation["scale"],"answer_match":hit}
            paired[qid][arm] = hit
            traces.append(trace)
        write_jsonl(OUT / f"{arm}_traces.jsonl",traces)
        def summarize(rows):
            return {"questions":len(rows),"answered":sum(bool((r["execution"] or {}).get("answer")) for r in rows),
                    "answer_match":sum(r["answer_match"] for r in rows),
                    "paragraph_eligible":sum(r["paragraph_hit"] is not None for r in rows),
                    "paragraph_hit":sum(r["paragraph_hit"] is True for r in rows),
                    "paragraph_all":sum(r["paragraph_all"] is True for r in rows),
                    "failure_stages":dict(Counter(r["failure"]["stage"] for r in rows if r["failure"])),
                    "failure_codes":dict(Counter(r["failure"]["code"] for r in rows if r["failure"])),
                    "answered_mismatches":[r["question_id"] for r in rows if not r["answer_match"]
                                           and (r["execution"] or {}).get("answer")]}
        summaries[arm] = {"overall":summarize(traces),
                          "by_stratum":{s:summarize([r for r in traces if r["stratum"]==s]) for s in STRATA}}
    compared = {name:[qid for qid, r in paired.items() if (r["table"],r["table_text"]) == pattern]
                for name, pattern in {"both_match":(True,True),"table_text_only":(False,True),
                                      "table_only":(True,False),"neither_matches":(False,False)}.items()}
    result = {"sample_sha256":sha(OUT/"frozen_sample.json"),"model":env.get("OPENAI_MODEL"),
              "shared_text_assisted_table_interpretation":True,
              "contexts":reports,"arms":summaries,"paired":compared}
    save(OUT/"evaluation.json",result)
    print(json.dumps({"arms":{arm:s["overall"] for arm,s in summaries.items()},
                      "paired":{k:len(v) for k,v in compared.items()}},indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage",choices=["freeze","run"])
    (freeze if parser.parse_args().stage == "freeze" else run)()

