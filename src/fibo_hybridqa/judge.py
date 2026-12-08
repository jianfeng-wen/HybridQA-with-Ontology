"""Diagnose evaluation traces using bounded, evidence-preserving replays."""
from decimal import Decimal
from typing import get_args

from .observation_retrieval import candidate_graph
from .qa_operators import Query, execute


def observation_selector(row, dimensions):
    return {kind: dimensions[ids[0]] for kind, ids in row["bindings"].items() if len(ids) == 1}


def numeric_match(answer, expected):
    return bool(answer and answer["kind"] == "numeric" and
                Decimal(answer["value"]) == Decimal(expected))


def observation_index(graph):
    cells = {}
    for row in graph["observations"]:
        cells.setdefault(row["cell_id"], []).append(row)
    return cells


def judge(trace, graph, alternate=None, *, source_locations=None):
    """Return separate findings for upstream blockers and independently checked downstream gaps."""
    reference = trace["reference_cells"]
    cells = observation_index(graph)
    candidates = {r["cell_id"] for r in trace["candidates"]}
    expected_kind = trace["reference_kind"]
    result = {"case_id":trace["case_id"],"arm":trace["arm"],"context_id":graph["context_id"],
              "reference_cells":reference,"findings":[],"replays":[]}
    dimensions = {d["id"]:d["label"] for d in graph["dimensions"]}

    def finding(stage, code, locations, suggestion):
        result["findings"].append({"stage":stage,"code":code,"cells":locations,"suggestion":suggestion})

    missing = [key for key in reference if key not in cells]
    if missing:
        finding("construction","reference_cells_missing",missing,"Review the table interpretation and evidence bindings.")
        return result
    if any(len(cells[key]) != 1 for key in reference):
        finding("construction","duplicate_reference_locations",reference,"Resolve duplicate observations before replay.")
        return result

    missed = [key for key in reference if key not in candidates]
    if missed:
        finding("retrieval","reference_outside_candidates",missed,"Check ranking, top-k and coverage of scoped references.")

    if alternate and alternate["status"] == "source_verified_after_run" and expected_kind == "numeric":
        keys = alternate["cells"]
        if all(len(cells.get(k, [])) == 1 for k in keys) and set(keys) <= candidates:
            query = {"operation":alternate["operation"],"selectors":[
                observation_selector(cells[key][0],dimensions) for key in keys
            ]}
            replay = execute(candidate_graph(graph,trace["candidates"]),query)
            verified = (numeric_match(replay["answer"],trace["reference_answer"])
                        and [item["cell_id"] for item in replay["operands"]] == keys
                        and bool(alternate["evidence"]) and source_locations is not None
                        and all(entry["quote"].strip() and entry["quote"] in source_locations.get(entry["source_id"],"")
                                for entry in alternate["evidence"]))
            result["replays"].append({"type":"alternate_evidence","verified":verified,"execution":replay})
            if verified:
                finding("evaluation","valid_alternate_evidence",keys,"Keep fixed recall and allow this reviewed alternate evidence in a separate score.")
                return result

    if trace["answer_match"]:
        return result

    if expected_kind == "list":
        unscaled = [key for key in reference if cells[key][0].get("normalization_status") == "reported_only"]
        if unscaled and ((trace.get("failure") or {}).get("code") == "normalization_scale_unknown"):
            finding("construction","normalization_scale_unknown",unscaled,
                    "Keep source-reported values; normalize only after locating a monetary multiplier in the source.")
            return result
        forced_rows = [cells[key][0] for key in reference]
        uncategorized = [row["cell_id"] for row in forced_rows
                         if len(row["bindings"].get("category",[])) != 1]
        if uncategorized:
            finding("construction","missing_category_binding",uncategorized,
                    "Review row labels and group components under the source-supported common metric.")
            return result
        forced_graph = candidate_graph(graph,[{"observation_id":r["id"]} for r in forced_rows])
        outputs = [execute(forced_graph,{"operation":"lookup","selectors":[observation_selector(row,dimensions)]})
                   for row in forced_rows]
        actual = []
        for row, out in zip(forced_rows,outputs,strict=True):
            category = row["bindings"].get("category",[])
            if len(category) == 1 and out["answer"]:
                actual.append((dimensions[category[0]],Decimal(out["answer"]["value"])))
        expected = [(label,Decimal(value)) for label,value in trace["reference_answer"]]
        verified = len(actual) == len(reference) and sorted(actual) == sorted(expected)
        result["replays"].append({"type":"force_all_reference_observations","verified":verified,
                                  "execution":outputs})
        operations = get_args(Query.model_fields["operation"].annotation)
        if verified and "list_observations" not in operations:
            finding("operators","list_output_missing",reference,"Add a typed list operation for category and amount pairs.")
        return result

    query = ((trace.get("plan") or {}).get("query") or {})
    if (expected_kind == "numeric" and len(reference) == 1 and not missed
        and trace["selected_cells"] == reference and query.get("operation") == "text"):
        row = cells[reference[0]][0]
        replay = execute(candidate_graph(graph,trace["candidates"]),
                         {"operation":"lookup","selectors":[observation_selector(row,dimensions)]})
        verified = (numeric_match(replay["answer"],trace["reference_answer"])
                    and [o["cell_id"] for o in replay["operands"]] == reference)
        result["replays"].append({"type":"replace_text_with_lookup","verified":verified,"execution":replay})
        if verified:
            finding("planning","numeric_lookup_routed_to_text",reference,
                    "Route recorded useful life in years and other requested amounts to numeric lookup.")
            return result

    if not result["findings"]:
        failure = trace.get("failure") or {}
        finding(failure.get("stage","selection"),failure.get("code","answer_mismatch"),
                trace["selected_cells"],"Inspect the observed plan, operands and reference together.")
    return result

