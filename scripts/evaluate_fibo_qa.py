"""Evaluate rank and downstream question answering with and without ontology references."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.observation_retrieval import candidate_graph, rank
from fibo_hybridqa.query_planner import PROMPT, answer_question
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa.schema_workflow import digest
from fibo_hybridqa.table_interpretation import compact

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/fibo_qa_pilot"
FOLDERS = {"actuarial":"2c2f3fee70776a0a", "assets":"54260d5ec5ecc87c", "sales":"78256e14c29fa388"}
ALLOWED = {"category":"broader_category", "unit":"unit_model", "subject":"organization_type"}


def reference_index(profile, graphs):
    reviewed = read(ROOT/"outputs/sales_pilot/final_review.json")["items"]
    ontology = read(ROOT/"outputs/fibo_index_complete.json")
    terms = {t["iri"]:t for t in ontology["terms"]}
    index = {}
    for name, graph in graphs.items():
        context = graph["context_id"]
        record = read(ROOT/"outputs/table_interpretation/development"/FOLDERS[name]/"interpretation.json")
        locations, _ = compact(record["source"])
        source = {l["source_id"]:l["text"] for l in locations.values()}
        by_dimension = {}
        for dimension in graph["dimensions"]:
            kind, label = dimension["kind"], dimension["label"]
            for review in reviewed:
                if not (review["reference_usable"] and review["context_id"] == context
                        and review["purpose"] == ALLOWED.get(kind)):
                    continue
                currency_label = (kind == "unit" and review["label"] == "$" and
                                  dimension["unit_kind"] == "money" and label == "$ in thousands" and
                                  any(e["quote"] == "$" for e in dimension["evidence"]))
                if review["label"].casefold() != label.casefold() and not currency_label:
                    continue
                cited = [{"source_id":sid,"quote":text} for sid,text in review["source_text"].items()
                         if source.get(sid) == text]
                if not cited:
                    raise ValueError("Reviewed source no longer agrees with graph source")
                term = terms[review["iri"]]
                by_dimension.setdefault(dimension["id"],[]).append({
                    "iri":term["iri"],"labels":term["labels"],"definitions":term["definitions"],
                    "purpose":review["purpose"],"review_origin":"engineering_scoped_review",
                    "review_id":review["concept_id"],"evidence":cited})
        if name == "assets":
            term, = [t for iri,t in terms.items() if iri.endswith("/Ownership/IntangibleAsset")]
            for addition in profile["asset_additions"]:
                dimension, = [d for d in graph["dimensions"] if d["kind"] == "category"
                              and d["label"] == addition["label"]]
                assert locations[addition["cell"]]["text"] == dimension["label"]
                assert all(word in locations["p0"]["text"].lower() for word in ("intangible","assets"))
                assert locations[addition["section"]]["text"].strip()
                by_dimension.setdefault(dimension["id"],[]).append({
                    "iri":term["iri"],"labels":term["labels"],"definitions":term["definitions"],
                    "purpose":"broader_category","review_origin":"source_checked_engineering_addition",
                    "review_id":None,"evidence":[{"source_id":locations[key]["source_id"],"quote":locations[key]["text"]}
                                             for key in ("p0",addition["cell"],addition["section"])]})
        index[name] = {"context_id":context,"graph_sha256":digest(graph),"dimensions":by_dimension,
                       "observations":[{"cell_id":o["cell_id"],"observation_id":o["id"],
                                        "reference_dimension_ids":[d for v in o["bindings"].values() for d in v
                                                                   if d in by_dimension]}
                                       for o in graph["observations"]]}
    return index


def matches(result, case):
    answer = (result["execution"] or {}).get("answer")
    if case.get("expected_abstention"):
        return answer is None and (result["failure"] or {}).get("code") in {
            "insufficient_information","unsupported_operation","ambiguous","no_matching_observation"}
    if answer is None:
        return False
    if "value" in case:
        return answer["kind"] == "numeric" and Decimal(answer["value"]) == Decimal(case["value"])
    return answer["kind"] == "text" and case["text"].casefold() in answer["value"].casefold()


def main():
    profile = read(ROOT/"configs/fibo_qa_pilot.json")
    graphs = {k:read(ROOT/"outputs/interpreted_graphs/development"/v/"observations.json")
              for k,v in FOLDERS.items()}
    index = reference_index(profile,graphs)
    OUT.mkdir(parents=True,exist_ok=True)
    save(OUT/"observation_index.json",index)
    for case in profile["cases"]:
        available = {o["cell_id"] for o in graphs[case["table"]]["observations"]}
        if not set(case["cells"]) <= available:
            raise ValueError(f"Reference cells missing for {case['id']}")
    env = dotenv_values(ROOT/".env")
    client = ModelClient(env)
    groups = (("labels",False),("labels_fibo",True))

    def solve(job):
        case, (arm, enabled) = job
        graph = graphs[case["table"]]
        refs = index[case["table"]]["dimensions"] if enabled else None
        candidates = rank(graph,case["question"],refs,profile["top_k"])
        result = answer_question(candidate_graph(graph,candidates),case["question"],client)
        selected = [o["cell_id"] for o in (result["execution"] or {}).get("operands",[])]
        gold = set(case["cells"])
        positive = bool(gold)
        ranks = {c["cell_id"]:i+1 for i,c in enumerate(candidates) if c["cell_id"] in gold}
        return {**result,"case_id":case["id"],"group":case["group"],"arm":arm,
                "reference_cells":case["cells"],"reference_answer":case.get("value",case.get("text")),
                "expected_abstention":not positive,"candidates":candidates,"reference_ranks":ranks,
                "all_reference_recalled":gold <= ranks.keys() if positive else None,
                "evidence_match":selected == case["cells"] if positive else None,
                "answer_match":matches(result,case),
                "returned_no_answer":not bool((result["execution"] or {}).get("answer"))}

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            traces = list(pool.map(solve, [(c,g) for c in profile["cases"] for g in groups]))
    finally:
        client.close()
    with (OUT/"traces.jsonl").open("w",encoding="utf-8") as stream:
        for item in traces:
            stream.write(json.dumps(item,ensure_ascii=False)+"\n")
    def summarize(rows):
        return {"questions":len(rows),"retrieval_eligible":sum(r["all_reference_recalled"] is not None for r in rows),
                "all_reference_recalled":sum(r["all_reference_recalled"] is True for r in rows),
                "evidence_match":sum(r["evidence_match"] is True for r in rows),
                "answer_match":sum(r["answer_match"] for r in rows),
                "failures":dict(Counter(r["failure"]["code"] for r in rows if r["failure"]))}
    arms = {}
    for arm,_ in groups:
        rows = [r for r in traces if r["arm"]==arm]
        arms[arm] = {"overall":summarize(rows),"by_group":{
            group:summarize([r for r in rows if r["group"]==group]) for group in sorted({r["group"] for r in rows})}}
    paired = []
    for old,new in zip(traces[::2],traces[1::2],strict=True):
        old_cells = [hit["cell_id"] for hit in old["candidates"]]
        new_cells = [hit["cell_id"] for hit in new["candidates"]]
        paired.append({"case_id":old["case_id"],"labels_ranks":old["reference_ranks"],
                       "fibo_ranks":new["reference_ranks"],"labels_answer_match":old["answer_match"],
                       "fibo_answer_match":new["answer_match"],"ranking_changed":old_cells != new_cells,
                       "candidate_set_changed":set(old_cells) != set(new_cells),
                       "boost_applied":any(hit["fibo_boost"] for hit in new["candidates"])})
    report = {"model":env["OPENAI_MODEL"],"top_k":profile["top_k"],"planner_prompt_sha256":digest(PROMPT),
              "profile_sha256":digest(profile),"mapped_dimensions":sum(len(i["dimensions"]) for i in index.values()),
              "arms":arms,"paired":paired}
    save(OUT/"evaluation.json",report)
    diagnostics = []
    for probe in read(ROOT/"configs/fibo_qa_retrieval_probes.json"):
        graph = graphs[probe["table"]]
        refs = index[probe["table"]]["dimensions"]
        old = rank(graph,probe["question"],limit=probe["top_k"])
        new = rank(graph,probe["question"],refs,probe["top_k"])
        expected = set(probe["cells"])
        diagnostics.append({**probe,"labels_candidates":old,"fibo_candidates":new,
                            "labels_reference_hits":len(expected & {c["cell_id"] for c in old}),
                            "fibo_reference_hits":len(expected & {c["cell_id"] for c in new})})
    save(OUT/"retrieval_probes.json",{"scope":"Exploratory retrieval-only controls after the main run; "
                                    "no planning or QA score. Targets are locally inspected or reviewed subsets.",
                                    "items":diagnostics})
    print(json.dumps({"arms":{arm:s["overall"] for arm,s in arms.items()},
                      "boosted_questions":sum(r["boost_applied"] for r in paired),
                      "probe_hits":[(r["labels_reference_hits"],r["fibo_reference_hits"]) for r in diagnostics]},
                     ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

