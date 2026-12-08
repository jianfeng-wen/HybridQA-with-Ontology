"""Materialize a source-aligned view for the independent construction audit."""
from collections import Counter
from decimal import Decimal

from dotenv import dotenv_values

from fibo_hybridqa.candidate.row_runtime import RowRuntime
from fibo_hybridqa.table_interpretation import compact, number
from prepare_construction_quality import OUT
from prepare_formal_evaluation import ENV, RELEASE, TEST, read, save, sha, write_jsonl


def extract():
    manifest = read(OUT / "manifest.json")
    if sha(TEST) != manifest["dataset_sha256"] or sha(OUT / "annotations.json") != manifest["annotations_sha256"]:
        raise ValueError("Audit source or annotations changed")
    runtime = RowRuntime(RELEASE, dotenv_values(ENV))
    reference = read(OUT / "annotations.json")
    constructions = {r["context_id"]: r for r in read(OUT / "interpretation/summary.json")["results"]}
    prepared = {}
    obs_rows = []
    for table in reference["tables"]:
        cid = f"test_gold:{table['uid']}"
        entry = constructions[cid]
        if entry["status"] != "success":
            for expected in table["observations"]:
                obs_rows.append({"table": table["tag"], "cell": expected["cell"], "expected": expected,
                                 "available": False, "construction_error": entry})
            continue
        record = read(OUT / "interpretation" / entry["file"])
        original, graph, audit = runtime.build_views(record)
        prepared[table["tag"]] = (graph, record["source"])
        target = OUT / "graphs" / f"{table['tag']}.json"
        target.parent.mkdir(exist_ok=True)
        save(target, {"context_id": cid, "prior_count": len(original["observations"]),
                      "candidate_count": len(graph["observations"]), "audit": audit, "graph": graph})
        dims = {d["id"]: d for d in graph["dimensions"]}
        locations, _ = compact(record["source"])
        available = {o["cell_id"]: o for o in graph["observations"]}
        for expected in table["observations"]:
            cell = expected["cell"]
            ob = available.get(cell)
            row = {"table": table["tag"], "cell": cell, "expected": expected, "available": ob is not None,
                   "raw": locations[cell]["text"], "source_anchors": {k: locations[k] for k in expected["anchors"]}}
            if ob:
                bound = {axis: [dims[k] for k in keys] for axis, keys in ob["bindings"].items()}
                unit, = bound["unit"]
                factor = Decimal("0.01") if expected["unit"]["kind"] == "percent" else Decimal(expected["unit"]["scale"])
                expected_value = number(locations[cell]["text"]) * factor
                row.update(dimensions=bound, normalized=ob["normalized_value"], expected_normalized=str(expected_value),
                           factor=ob["normalization_factor"], unit_check={
                               "kind": unit["unit_kind"] == expected["unit"]["kind"],
                               "scale": unit["scale"] == expected["unit"]["scale"],
                               "currency": ob["currency"] == expected["unit"]["currency"],
                               "normalized_value": ob["normalized_value"] is not None
                                                   and Decimal(ob["normalized_value"]) == expected_value},
                           backed_by_raw_cell=any(e["source_id"] == locations[cell]["source_id"]
                                                  and e["quote"] == locations[cell]["text"] for e in ob["evidence"]),
                           links=ob["text_links"])
            obs_rows.append(row)
    link_rows = []
    for expected in reference["table_text_checks"]:
        graph_source = prepared.get(expected["table"])
        obs, peers = None, []
        if graph_source:
            graph, source = graph_source
            locations = compact(source)[0]
            obs = next((o for o in graph["observations"] if o["cell_id"] == expected["cell"]), None)
            if obs:
                peers = [link for link in obs["text_links"] if link["evidence"]["source"] == expected["paragraph"]]
            evidence = {"cell": locations[expected["cell"]], "paragraph": locations[expected["paragraph"]]}
        else:
            evidence = None
        link_rows.append({**expected, "observation_available": obs is not None, "source": evidence, "links": peers})
    write_jsonl(OUT / "observation_evidence.jsonl", obs_rows)
    write_jsonl(OUT / "table_text_evidence.jsonl", link_rows)
    print("observations", len(obs_rows), Counter(o["available"] for o in obs_rows))
    for r in obs_rows:
        print(r["table"], r["cell"], r.get("raw"), r.get("unit_check"),
              {k: [(d["label"], [a["source"] for a in d["evidence"]]) for d in v]
               for k, v in r.get("dimensions", {}).items() if v})
    for r in link_rows:
        print(r["table"], r["cell"], r["paragraph"], r["label"],
              [(x["relation"], x["applicability"], x["evidence"]["quote"][:200]) for x in r["links"]])


if __name__ == "__main__":
    extract()

