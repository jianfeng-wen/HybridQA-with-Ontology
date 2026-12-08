"""Evidence-bound monetary units for the reporting-basis calculation path."""
from copy import deepcopy
from decimal import Decimal
import re

from . import feedback_workflow as feedback
from . import reporting_basis_workflow as basis
from .candidate.monetary_units import LONG_SCALE, _markers
from .table_interpretation import CURRENCIES, compact

FIELD = "monetary_unit"
CHECK = "verify_compatible_monetary_units"
CONTRACT = {"require_explicit_currency_for": ["difference"], "require_verified_multiplier": True,
            "allowed_multipliers": [1, 1000, 1000000, 1000000000],
            "bare_dollar": "unknown", "cross_currency": "reject"}


def annotate_graph(graph, source, schema):
    spec = schema.get("instance_constraints", {}).get(FIELD)
    if not spec:
        return graph
    if (spec["bare_dollar"] != "unknown" or spec["cross_currency"] != "reject"
            or not spec["require_verified_multiplier"]):
        raise ValueError("Unsupported monetary unit contract")
    loc, _ = compact(source)
    dimensions = {d["id"]: d for d in graph["dimensions"]}
    observations = []
    for row in graph["observations"]:
        ids = row["bindings"].get("unit", [])
        unit = dimensions[ids[0]] if len(ids) == 1 else None
        if not unit or unit["unit_kind"] != "money":
            observations.append(row)
            continue
        proof = [{"location": item["source"], "quote": item["quote"]} for item in unit["evidence"]
                 if item["source"] in loc and item["quote"] and item["quote"] in loc[item["source"]]["text"]]
        text = " ".join([*(e["quote"] for e in proof), row["raw_value"]])
        compact_units = [mark for e in proof for mark in _markers(e["quote"])]
        currencies = {code for code, pattern in CURRENCIES.items() if re.search(pattern, text, re.I)}
        currencies.update(code for _, code in compact_units if code)
        if "£" in text:
            currencies.add("GBP")
        factors = {m for m, _ in compact_units}
        for e in proof:
            factors.update(m for m, pattern in LONG_SCALE.items() if re.search(pattern, e["quote"], re.I))
            if re.search(r"['’‘]\s*000\b", e["quote"]):
                factors.add(1000)
        factor = Decimal(row["normalization_factor"]) if row.get("normalization_factor") else None
        value = row.get("normalized_value")
        agrees = (factor in spec["allowed_multipliers"] and bool(proof) and value is not None
                  and Decimal(value) == Decimal(row["reported_number"]) * factor
                  and ((factor == 1 and not factors) or factors == {factor}))
        disagreement = currencies and row.get("currency") and row["currency"] not in currencies
        status = "conflict" if len(currencies) > 1 or disagreement else "verified" if currencies else "unknown"
        details = {"currency": next(iter(currencies)) if status == "verified" else None,
                   "currency_status": status, "multiplier": str(factor) if factor is not None else None,
                   "multiplier_status": "verified" if agrees else "unverified", "evidence": proof}
        observations.append({**row, FIELD: details})
    return {**graph, "observations": observations}


def citation_pack(rows, source):
    loc, _ = compact(source)
    keys = dict.fromkeys(k for row in rows for k in [
        row["cell_id"], *(item["location"] for field in (basis.FIELD, FIELD)
                          for item in row.get(field, {}).get("evidence", []))
    ])
    return [{"location": k, "quote": loc[k]["text"]} for k in keys if loc.get(k, {}).get("text", "").strip()]


def normalize_view(graph, rows):
    """Use one comparable unit identity for operands whose values are in base units."""
    selected = {row["id"] for row in rows}
    unit_id = "verified-canonical-money-unit"
    if any(d["id"] == unit_id for d in graph["dimensions"]):
        raise ValueError("Reserved canonical unit ID")
    currency = rows[0][FIELD]["currency"]
    dimension = {"id": unit_id, "kind": "unit", "label": currency or "money, currency unknown",
                 "unit_kind": "money", "scale": 1, "evidence": []}
    observations = [{**row, "currency": currency, "bindings": {**row["bindings"], "unit": [unit_id]}}
                    if row["id"] in selected else row for row in graph["observations"]]
    return {**graph, "observations": observations, "dimensions": [*graph["dimensions"], dimension]}


def execute(function, graph, source, question, action, schema):
    settings = schema.get("instance_constraints", {}).get(FIELD, {})
    steps = function["operations"][action.operation]
    inner = {"operations": {action.operation: [step for step in steps if step != CHECK]}}
    by_cell = {row["cell_id"]: row for row in graph["observations"]}
    rows = [by_cell[cell] for cell in action.cells if cell in by_cell]
    units = [row.get(FIELD) for row in rows]
    if CHECK not in steps:
        return {**basis.execute_basis(inner, graph, source, question, action), "monetary_units": units}
    if not settings:
        raise ValueError("Monetary operator requires a frozen Schema contract")

    def reject(code):
        return {"answer": None, "failure": {"stage": "calculation", "code": code},
                "operand_cells": action.cells, "monetary_units": units, "steps": steps,
                "citations": citation_pack(rows, source)}

    if (len(rows) != (1 if action.operation == "lookup" else 2)
            or len(rows) != len(action.cells) or len(set(action.cells)) != len(rows)):
        return basis.execute_basis(inner, graph, source, question, action)
    if basis.FUNCTION_RULE in steps:
        bases = [row.get(basis.FIELD) for row in rows]
        if any(not b or b["status"] != "verified" for b in bases):
            return reject("unverified_reporting_basis")
        if len({(b["value"], b["paragraph"]) for b in bases}) != 1:
            return reject("mixed_reporting_basis")
        original = bool(basis.ORIGINAL.search(question))
        restated = bool(basis.RESTATEMENT_QUESTION.search(question))
        if original and restated:
            return reject("requested_mixed_reporting_basis")
        is_original = bases[0]["value"] == "original"
        if (original and not is_original) or (restated and is_original):
            return reject("requested_reporting_basis_not_matched")
    monetary = [u for u in units if u]
    if not monetary:
        return basis.execute_basis(inner, graph, source, question, action)
    if len(monetary) != len(units):
        return reject("incompatible_unit_family")
    if any(u["currency_status"] == "conflict" for u in units):
        return reject("conflicting_currency_evidence")
    if any(u["multiplier_status"] != "verified" for u in units):
        return reject("unverified_multiplier")
    currencies = {u["currency"] for u in units if u["currency"]}
    if len(currencies) > 1:
        return reject("different_currencies")
    if action.operation in settings["require_explicit_currency_for"] and any(not u["currency"] for u in units):
        return reject("unverified_currency")

    projected = normalize_view(graph, rows)
    result = basis.execute_basis(inner, projected, source, question, action)
    if not result.get("answer"):
        return result
    return {**result, "steps": steps, "monetary_units": units, "citations": citation_pack(rows, source)}


def judge(controls):
    for row in controls:
        observed = row["before"]
        if (observed["answer"] and row["action"]["operation"] == "difference"
                and any(unit and unit["currency_status"] != "verified" for unit in observed["monetary_units"])):
            return {"target": "reporting_basis_function", "operator": CHECK, "operations": ["difference", "lookup"],
                    "trigger": {"case_id": row["id"], "action": row["action"], "answer": observed["answer"],
                                "monetary_units": observed["monetary_units"]}}
    return None


def apply(function, patch):
    result = deepcopy(function)
    for op in patch["operations"]:
        steps = result["operations"][op]
        steps.insert(steps.index(basis.FUNCTION_RULE) + 1, patch["operator"])
    return result


def run_agent(function, graph, source, question, client, schema):
    rows = [row for row in graph["observations"] if basis.FIELD in row]
    labels = {d["id"]: d["label"] for d in graph["dimensions"]}
    catalog = [{"cell": row["cell_id"], **basis.observation_selector(row, labels),
                "basis": row[basis.FIELD]["value"], "currency": (row.get(FIELD) or {}).get("currency")}
               for row in rows]
    trace = {"context_id": graph["context_id"], "question": question,
             "workflow_route": "reporting_basis_and_monetary_react", "events": [], "execution": None, "failure": None}
    packet = {"question": question, "graph_catalog": catalog, "action_schema": feedback.AGENT_ACTIONS.json_schema()}
    for _ in range(4):
        packet["last_observation"] = trace["events"][-1]["observation"] if trace["events"] else None
        raw, usage, finish = client.complete(feedback.AGENT_PROMPT, packet)
        try:
            if finish != "stop":
                raise ValueError("Incomplete action")
            action = feedback.AGENT_ACTIONS.validate_python(basis.parse(raw))
        except (TypeError, ValueError):
            trace["events"].append({"action": None, "observation": {"code": "invalid_action"}, "usage": usage})
            continue
        if isinstance(action, basis.Abstain):
            trace["events"].append({"action": action.model_dump(), "observation": None, "usage": usage})
            trace["failure"] = {"stage": "agent", "code": "abstained", "reason": action.reason}
            return trace
        result = execute(function, graph, source, question, action, schema)
        trace["events"].append({"action": action.model_dump(), "observation": result, "usage": usage})
        if result["answer"] or result["citations"]:
            trace["execution"] = result
            if result["failure"]:
                trace["failure"] = {"stage": "calculation", "code": "abstained", "cause": result["failure"]}
            return trace
    trace["failure"] = {"stage": "agent", "code": "turn_budget_exhausted"}
    return trace
