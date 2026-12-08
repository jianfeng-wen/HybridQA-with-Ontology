"""Replay literal and paraphrased questions with and without approved FIBO references."""
from collections import defaultdict

from evaluate_fibo_holdout import CONSTRUCTION, ONTOLOGY, OUT as PILOT, freeze
from fibo_hybridqa.observation_retrieval import rank
from fibo_hybridqa.schema_workflow import digest
from prepare_formal_evaluation import ROOT, read, save, sha, write_jsonl
from run_formal_evaluation import read_lines

CASES = ROOT / "configs/fibo_paraphrase_cases.json"
OUT = ROOT / "outputs/fibo_paraphrase"
ARMS = ("local", "fibo")
FORMS = ("literal", "paraphrase")


def main():
    pilot = read(PILOT / "manifest.json")
    if sha(PILOT / "mapping_review.json") != pilot["mapping_sha256"] or sha(ONTOLOGY) != pilot["ontology_sha256"]:
        raise ValueError("Pilot mapping or ontology changed")
    cases = read(CASES)["pairs"]
    if len({r["id"] for r in cases}) != len(cases):
        raise ValueError("Duplicate pair IDs")
    graphs = {name: read(CONSTRUCTION / "graphs" / f"{name}.json")["candidate"]
              for name in sorted({c["table"] for c in cases})}
    graph_hashes = {name: digest(graph) for name, graph in graphs.items()}
    if any(value != pilot["graph_sha256"][name] for name, value in graph_hashes.items()):
        raise ValueError("Probe requires the original frozen candidate graphs")
    refs = defaultdict(dict)
    for row in read(PILOT / "mapping_review.json")["items"]:
        if row["status"] == "approved":
            refs[row["table"]][row["dimension_id"]] = [row["reference"]]
    prior = {row["question_id"]: row for row in read_lines(PILOT / "scored.jsonl") if row["arm"] == "local"}
    top_k = pilot["top_k"]
    for case in cases:
        graph = graphs[case["table"]]
        cells = {o["cell_id"]: o for o in graph["observations"]}
        expected = case["gold_cells"]
        if not expected or not set(expected) <= cells.keys():
            raise ValueError(f"Missing annotated observations for {case['id']}")
        if "original_id" in case:
            annotated = prior[case["original_id"]]
            if case["table"] != annotated["table"] or set(expected) != set(annotated["gold_cells"]):
                raise ValueError(f"Reference differs from original annotation for {case['id']}")
            case["literal"] = annotated["question"]
        dim = case["mapped_dimension"]
        if dim and (dim not in refs[case["table"]] or any(
            dim not in cells[cell]["bindings"].get("metric", []) for cell in expected
        )):
            raise ValueError(f"Approved target reference is unresolved for {case['id']}")

    OUT.mkdir(parents=True, exist_ok=True)
    freeze(OUT / "manifest.json", {"cases_sha256": sha(CASES), "pilot_manifest_sha256": sha(PILOT / "manifest.json"),
                                   "graph_sha256": graph_hashes, "mapping_sha256": pilot["mapping_sha256"],
                                   "top_k": top_k, "pairs": cases})
    traces, comparisons = [], []
    for case in cases:
        name = case["table"]
        graph = graphs[name]
        expected = case["gold_cells"]
        comparison = {"id": case["id"], "table": name, "mapped_target": bool(case["mapped_dimension"])}
        for form in FORMS:
            question = case[form]
            results = {}
            for arm in ARMS:
                ranking = rank(graph, question, refs[name] if arm == "fibo" else None,
                               len(graph["observations"]), include_evidence=True)
                positions = {hit["cell_id"]: i for i, hit in enumerate(ranking, start=1)}
                ranks = {cell: positions[cell] for cell in expected}
                results[arm] = {"ranks": ranks, "all_in_top_k": max(ranks.values()) <= top_k,
                                "all_in_top_3": max(ranks.values()) <= 3,
                                "mean_gold_rank": sum(ranks.values()) / len(ranks)}
                traces.append({"id": case["id"], "table": name, "form": form, "arm": arm,
                               "question": question, "gold_cells": expected, "ranking": ranking, **results[arm]})
            positives = [hit for hit in ranking if hit["fibo_boost"] > 0]
            comparison[form] = {**results, "rank_delta": {
                cell: results["local"]["ranks"][cell] - results["fibo"]["ranks"][cell] for cell in expected
            }, "boosted_gold": [h["cell_id"] for h in positives if h["cell_id"] in expected],
                "boosted_other": [h["cell_id"] for h in positives if h["cell_id"] not in expected]}
        comparisons.append(comparison)

    def summarize(subset):
        return {form: {
            "pairs": len(subset),
            "all_in_top_k": {arm: sum(row[form][arm]["all_in_top_k"] for row in subset) for arm in ARMS},
            "all_in_top_3": {arm: sum(row[form][arm]["all_in_top_3"] for row in subset) for arm in ARMS},
            "gold_rank_improved": sum(any(delta > 0 for delta in row[form]["rank_delta"].values()) for row in subset),
            "gold_rank_regressed": sum(any(delta < 0 for delta in row[form]["rank_delta"].values()) for row in subset),
            "gold_boosted": sum(bool(row[form]["boosted_gold"]) for row in subset),
            "distractor_boosted": sum(bool(row[form]["boosted_other"]) for row in subset),
        } for form in FORMS}

    write_jsonl(OUT / "rankings.jsonl", traces)
    summary = {"all": summarize(comparisons),
               "mapped_targets": summarize([r for r in comparisons if r["mapped_target"]]),
               "controls": summarize([r for r in comparisons if not r["mapped_target"]])}
    save(OUT / "report.json", {"manifest_sha256": sha(OUT / "manifest.json"),
                               "top_k": top_k, "summary": summary, "pairs": comparisons})
    print(summary)


if __name__ == "__main__":
    main()
