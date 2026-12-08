"""Audit FIBO references and reviewed partitions against source-only artifacts."""
from evaluate_function_library import graph_with_reviewed_partitions
from fibo_hybridqa.semantic_linking import payload
from fibo_hybridqa.table_interpretation import compact
from prepare_formal_evaluation import OUT, ROOT, digest, read, save
from run_formal_evaluation import read_lines

MAPPINGS = {
    "d1b5b0723a3c83bff8f3640c9689e9a8": [
        ("Municipal bonds", "Bonds/MunicipalBond", ["r2c0"], "class_reference"),
        ("Corporate bonds", "Bonds/CorporateBond", ["r3c0"], "class_reference"),
    ],
    "56ea088b0ceec7938d4c2131cf86235d": [
        ("Computer software", "Ownership/IntangibleAsset", ["r1c0", "p1"], "broader_category"),
        ("Client relationships", "Ownership/IntangibleAsset", ["r3c0", "p1"], "broader_category"),
        ("Trade names", "Ownership/IntangibleAsset", ["r4c0", "p1"], "broader_category"),
        ("Non-compete agreements", "Ownership/IntangibleAsset", ["r5c0", "p1"], "broader_category"),
    ],
}
PARTITIONS = {
    "4c0f552cf9c393cf1d3fc99026f93c9f": (list(range(2, 8)), 8, [1, 2, 3]),
    "d1b5b0723a3c83bff8f3640c9689e9a8": ([2, 3], 4, [1]),
    "58eaf446298eec4e8099090d51e77cec": ([3, 4, 5], 6, [1, 2]),
    "7f4f100eb8ea1c0d35ea646699df8978": ([2, 3, 4], 5, [4]),
}


def audit():
    folders = {r["context_id"]: r["folder"] for r in read(OUT / "graphs/summary.json")["results"]
               if r["status"] == "success"}
    graphs = {cid: read(OUT / "graphs" / f / "observations.json") for cid, f in folders.items()}
    source = {r["context_id"]: payload(r) for r in read_lines(OUT / "sources.jsonl")}
    ontology = read(ROOT / read(ROOT / "outputs/frozen_runtime/release.json")["resources"]["fibo_ontology_index"])
    result = {"review_origin": "engineering_source_review_without_questions_or_gold_in_audit",
              "references": {}, "partition_reviews": [], "reviewed_graphs": {},
              "graph_sha256": {cid: digest(g) for cid, g in graphs.items()}}
    for uid, mappings in MAPPINGS.items():
        cid = f"test_gold:{uid}"
        locations = compact(source[cid])[0]
        refs = result["references"][cid] = {}
        for label, suffix, anchors, purpose in mappings:
            dimension, = [d for d in graphs[cid]["dimensions"] if d["kind"] == "category" and d["label"] == label]
            term, = [t for t in ontology["terms"] if t["iri"].endswith("/" + suffix)]
            if locations[anchors[0]]["text"].strip() != label or anchors[0] not in {
                    v["source"] for v in dimension["evidence"]}:
                raise ValueError("Mapping disagrees with source or dimension")
            refs[dimension["id"]] = [{**{k: term[k] for k in ("iri", "labels", "definitions")},
                                      "purpose": purpose, "label": label,
                                      "evidence": [{"location": a, "quote": locations[a]["text"]} for a in anchors]}]

    for uid, (rows, total, columns) in PARTITIONS.items():
        cid = f"test_gold:{uid}"
        folder = folders.get(cid)
        if folder is None:
            result["partition_reviews"].append({"context_id": cid, "status": "unavailable"})
            continue
        original = OUT / "graphs" / folder / "observations.json"
        interpretation = OUT / "interpretation" / folder / "interpretation.json"
        profile = {"graph": original.relative_to(ROOT).as_posix(),
                   "interpretation": interpretation.relative_to(ROOT).as_posix(),
                   "graph_sha256": digest(graphs[cid]), "source_sha256": digest(source[cid]),
                   "columns": columns, "detail_rows": rows, "whole_row": total}
        try:
            graph = graph_with_reviewed_partitions(profile)
        except (ValueError, KeyError, ArithmeticError) as exc:
            result["partition_reviews"].append({"context_id": cid, "status": "rejected",
                                                "profile": profile, "reason": str(exc)})
            continue
        relative = f"graphs/{folder}/reviewed_observations.json"
        save(OUT / relative, graph)
        count = len(graph["partitions"]) - len(graphs[cid].get("partitions", []))
        result["partition_reviews"].append({"context_id": cid, "status": "accepted",
                                            "profile": profile, "added_relations": count})
        result["reviewed_graphs"][cid] = {"file": relative, "sha256": digest(graph)}
    save(OUT / "control_audit.json", result)
    print({k: len(result[k]) for k in ("references", "reviewed_graphs")})


if __name__ == "__main__":
    audit()

