"""Preserve fair-value measurement columns independently of assets and reporting periods."""
import re

from ..observation_retrieval import candidate_graph
from ..schema_workflow import digest
from ..table_interpretation import compact
from .arithmetic import CELL

LEVEL = re.compile(r"(?:Level\s*([123])|.*\(\s*Level\s*([123])\s*\))", re.I)
TOTAL = re.compile(r"Total\s+Fair\s+Value", re.I)
FAIR = re.compile(r"\bfair[ -]value\b", re.I)
LEVEL_WORD = re.compile(r"\blevels?\b|\bhierarchy\b", re.I)
QUESTION_LEVEL = re.compile(r"\blevel\s*([123])\b", re.I)
QUESTION_TOTAL = re.compile(r"\btotal\s+fair\s+value\b|\bfair\s+value\s+in\s+total\b", re.I)
VALUE_INTENT = re.compile(r"\b(?:fair value|how much|amounts?|values?|change|higher|lower)\b", re.I)
NON_VALUE = re.compile(r"\b(?:refer to|defined|definition|what is .+ based on|how .+ determined|which levels)\b", re.I)


def _fair_value_columns(source, locations):
    fair_context = any(FAIR.search(p["text"]) and LEVEL_WORD.search(p["text"]) for p in source["paragraphs"][:3])
    matches = []
    for row, width in enumerate(source["table"]["row_lengths"]):
        roles = {}
        for col in range(1, width):
            key = f"r{row}c{col}"
            label = locations.get(key, {}).get("text", "").strip()
            if level := LEVEL.fullmatch(label):
                role = "level_" + (level[1] or level[2])
            elif TOTAL.fullmatch(label) or (fair_context and label.casefold() == "total"):
                role = "total"
            else:
                continue
            roles[col] = (role, key)
        names = [role for role, _ in roles.values()]
        if len(names) == 4 and set(names) == {"level_1", "level_2", "level_3", "total"}:
            matches.append((row, roles))
    return matches[0] if len(matches) == 1 else None


def with_column_roles(graph, source):
    """Attach exact header roles to existing table observations without changing amounts or bindings."""
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Column evidence belongs to a different context")
    locations, _ = compact(source)
    layout = _fair_value_columns(source, locations)
    if not layout:
        return graph, {"status": "no_supported_header", "bindings": []}
    header_row, headers = layout
    dimensions = {d["id"]: d for d in graph["dimensions"]}
    by_col = {}
    for col, (code, key) in headers.items():
        level = None if code == "total" else int(code[-1])
        by_col[col] = {"id": "fair-value-column:" + digest([source["context_id"], key, code])[:16], "code": code,
                       "kind": "fair_value_total" if level is None else "fair_value_hierarchy_level",
                       "label": "Total Fair Value" if level is None else f"Level {level}", "level": level,
                       "header": {"location": key, "source_id": locations[key]["source_id"], "quote": locations[key]["text"]}}
    revised, audit = [], []
    for observation in graph["observations"]:
        match = CELL.fullmatch(observation["cell_id"])
        if observation.get("source_type") != "table_cell" or match is None:
            revised.append(observation)
            continue
        row, col = map(int, match.groups())
        role = by_col.get(col)
        loc = locations.get(observation["cell_id"], {})
        if (not role or row <= header_row or observation["source_id"] != loc.get("source_id")
                or observation["raw_value"] != loc.get("text")):
            revised.append(observation)
            continue
        labels = [dimensions[k] for axis in ("metric", "category", "scope") for k in observation["bindings"].get(axis, [])]
        anchored = any(FAIR.search(d["label"]) or any(e["source"] == role["header"]["location"] for e in d.get("evidence", []))
                       for d in labels)
        if not anchored:
            revised.append(observation)
            continue
        revised.append({**observation, "column_role_id": role["id"]})
        audit.append({"cell_id": observation["cell_id"], "column_role_id": role["id"],
                      "role": role["code"], "header": role["header"]})
    roles = list(by_col.values())
    return {**graph, "observations": revised, "column_roles": roles}, {
        "status": "bound" if audit else "no_bound_observations", "header_row": header_row,
        "roles": roles, "bindings": audit}


def select_question_role(graph, question):
    if not graph.get("column_roles") or NON_VALUE.search(question) or not VALUE_INTENT.search(question):
        return graph, None
    requested = {f"level_{n}" for n in QUESTION_LEVEL.findall(question)}
    if QUESTION_TOTAL.search(question):
        requested.add("total")
    if len(requested) != 1:
        return graph, None
    code, = requested
    role = next((r for r in graph["column_roles"] if r["code"] == code), None)
    if not role:
        return graph, None
    retained = [r for r in graph["observations"] if r.get("column_role_id") == role["id"]]
    view = candidate_graph(graph, [{"observation_id": r["id"]} for r in retained])
    return view, {"requested_role": code, "header": role["header"],
                  "candidate_cells": [r["cell_id"] for r in retained]}

