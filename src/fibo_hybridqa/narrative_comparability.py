"""Bind explicit narrative comparability and ground prerequisite refusals."""
from datetime import datetime
import re

from . import monetary_feedback as money
from . import reporting_basis_workflow as basis
from .table_interpretation import compact

CONTRACT = {"binding_kinds": ["shared_metric_definition", "retrospective_standard_alignment"],
            "require_source_evidence": True, "preserve_existing_bindings": True}
DATE = r"(\d{1,2} [A-Za-z]+ \d{4})"
ADOPTION = re.compile(r"\badopted\b[^.]*\bIFRS\s*16\b[^.]*\bfrom\s+" + DATE, re.I)
RETROSPECTIVE = re.compile(r"\byear ended\s+" + DATE
                           + r"\s+has been restated for IFRS\s*16\b[^.]*\bfully retrospective\b", re.I)
CURRENT_YEAR = re.compile(r"\bfor the year ended\s+" + DATE, re.I)
EXPLICIT_CURRENCY = re.compile(r"\bcurrency\b[^.?]*\bexplicitly\s+(?:identified|stated|specified)\b", re.I)


def normalized(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def location_evidence(loc, keys):
    return [{"location": key, "quote": loc[key]["text"]} for key in dict.fromkeys(keys)
            if key in loc and loc[key]["text"].strip()]


def row_key(cell):
    position = basis.CELL.fullmatch(cell)
    return int(position[1]) if position else None


def date_of(match):
    try:
        return datetime.strptime(match[1], "%d %B %Y").date()
    except ValueError:
        return None


def definitions(loc, observed):
    """Find explicit same-line exclusion definitions without applying them to other rows."""
    for key, item in loc.items():
        if not key.startswith("p"):
            continue
        for match in re.finditer(r"(?:^|(?<=\.)\s+)Net debt excludes IFRS\s*16 lease liabilities\b", item["text"], re.I):
            for row, values in observed.items():
                label = loc.get(f"r{row}c0", {}).get("text", "")
                if normalized(label) == "net debt" and len(values) >= 2:
                    yield values, {"value": "consistent_definition", "status": "verified", "paragraph": key,
                                   "binding_kind": "shared_metric_definition", "scope": match[0],
                                   "evidence": location_evidence(loc, [f"r{row}c0", key])}


def retrospective(loc, observed, years):
    """Link audited periods within one statement for the explicitly restated standard."""
    current = [(k, CURRENT_YEAR.search(item["text"])) for k, item in loc.items() if k.startswith("p")]
    current = [(k, date_of(m)) for k, m in current if m]
    if len({date for _, date in current}) != 1 or current[0][1] is None:
        return
    current_key, current_date = current[0]
    notes = []
    for key, item in loc.items():
        if key.startswith("p") and (adoption := ADOPTION.search(item["text"])) and (prior := RETROSPECTIVE.search(item["text"])):
            adoption_date, prior_date = date_of(adoption), date_of(prior)
            if prior_date and adoption_date and prior_date < adoption_date <= current_date and current_date.year == prior_date.year + 1:
                notes.append((key, prior_date.year))
    if len(notes) != 1:
        return
    paragraph, prior_year = notes[0]
    prior_headers = [k for k, item in loc.items() if basis.CELL.fullmatch(k) and row_key(k) <= 2
                     and re.search(rf"\b{prior_year}\b.*\brestated\b", item["text"], re.I)]
    current_headers = [k for k, item in loc.items() if basis.CELL.fullmatch(k) and row_key(k) <= 2
                       and item["text"].strip() == str(current_date.year)]
    if len(prior_headers) != 1 or len(current_headers) != 1:
        return
    before, after = prior_headers[0], current_headers[0]
    columns = {basis.CELL.fullmatch(before)[2]: prior_year, basis.CELL.fullmatch(after)[2]: current_date.year}
    if len(columns) != 2:
        return
    for values in observed.values():
        pair = [row for row in values if columns.get(basis.CELL.fullmatch(row["cell_id"])[2], -1)
                in years.get(row["id"], set())]
        if len(pair) == 2 and {n for r in pair for n in years[r["id"]]} == set(columns.values()):
            yield pair, {"value": "aligned_standard", "status": "verified", "paragraph": paragraph,
                         "binding_kind": "retrospective_standard_alignment", "scope": "IFRS 16",
                         "evidence": location_evidence(loc, [before, after, current_key, paragraph])}


def bind(graph, source, schema):
    spec = schema.get("instance_constraints", {}).get("narrative_comparability")
    if not spec:
        return graph, []
    if not spec["require_source_evidence"] or not spec["preserve_existing_bindings"]:
        raise ValueError("Narrative comparability requires source evidence and unchanged explicit bindings")
    loc, _ = compact(source)
    dims = {d["id"]: d["label"] for d in graph["dimensions"]}
    observed, years = {}, {}
    for row in graph["observations"]:
        key = row_key(row["cell_id"])
        if key is None or row["normalized_value"] is None:
            continue
        period = " ".join(dims[id] for id in row["bindings"].get("period", []))
        found = {int(n) for n in basis.YEAR.findall(period)}
        if len(found) == 1:
            observed.setdefault(key, []).append(row)
            years[row["id"]] = found
    decisions, bindings = [], {}
    for rows, proposal in [*definitions(loc, observed), *retrospective(loc, observed, years)]:
        if proposal["binding_kind"] not in spec["binding_kinds"]:
            continue
        if any(basis.FIELD in row or row["id"] in bindings for row in rows):
            continue
        scopes = {tuple(row["bindings"].get("metric", [])) for row in rows}
        if len(scopes) != 1 or not next(iter(scopes)):
            continue
        decisions.append({**proposal, "cells": [row["cell_id"] for row in rows]})
        bindings.update({row["id"]: proposal for row in rows})
    return {**graph, "observations": [
        {**row, basis.FIELD: bindings[row["id"]]} if row["id"] in bindings else row
        for row in graph["observations"]]}, decisions


def requested_rows(graph, source, question):
    """Resolve exact row-label mentions and expressly requested years for prerequisite checks."""
    loc, _ = compact(source)
    labels = {d["id"]: d["label"] for d in graph["dimensions"]}
    words = " " + normalized(question) + " "
    candidates = []
    for row in graph["observations"]:
        idx = row_key(row["cell_id"])
        label = normalized(loc.get(f"r{idx}c0", {}).get("text", ""))
        if not label or f" {label} " not in words:
            continue
        period = " ".join(labels[id] for id in row["bindings"].get("period", []))
        years = set(basis.YEAR.findall(period))
        if len(years) == 1:
            candidates.append((label, next(iter(years)), row))
    if not candidates:
        return []
    longest = max(len(label) for label, _, _ in candidates)
    years = list(dict.fromkeys(basis.YEAR.findall(question)))
    result = [[row for label, period, row in candidates if period == year and len(label) == longest] for year in years]
    return [rows[0] for rows in result] if result and all(len(rows) == 1 for rows in result) else []


def prerequisite_refusal(graph, source, question):
    rows = requested_rows(graph, source, question)
    if EXPLICIT_CURRENCY.search(question) and len(rows) >= 2:
        units = [row.get(money.FIELD) for row in rows]
        if all(units) and any(unit["currency_status"] == "unknown" for unit in units):
            return refusal("unverified_currency", rows, source)
    if len(rows) != 1 or not basis.ORIGINAL.search(question) or re.search(r"\b(?:compare|difference|change)\b", question, re.I):
        return None
    existing = rows[0].get(basis.FIELD)
    if existing and existing["status"] == "verified" and existing["value"] in {"recast", "restated", "aligned_standard"}:
        return refusal("requested_reporting_basis_not_matched", rows, source)
    return None


def refusal(code, rows, source):
    citations = money.citation_pack(rows, source)
    if not citations:
        return None
    messages = {
        "unverified_currency": "The cited source states the displayed unit but does not identify the currency.",
        "requested_reporting_basis_not_matched": "The cited observation is restated or recast. The requested original-basis observation is not available in this graph."
    }
    return {"answer": None, "failure": {"stage": "verification", "code": code, "reason": messages[code]},
            "operand_cells": [row["cell_id"] for row in rows], "citations": citations}


def run_agent(function, graph, source, question, client, schema):
    rejected = prerequisite_refusal(graph, source, question)
    if rejected:
        return {"context_id": graph["context_id"], "question": question,
                "workflow_route": "reporting_basis_and_monetary_react",
                "events": [{"action": {"action": "verify_prerequisites", "actor": "runtime"},
                            "observation": rejected}], "execution": rejected,
                "failure": {"stage": "verification", "code": "abstained", "cause": rejected["failure"]}}
    def available(binding):
        kind = binding.get("binding_kind")
        if kind == "retrospective_standard_alignment":
            standards = {s for s in re.findall(r"\bIFRS\s*(\d+)\b", question, re.I)}
            return standards == {"16"}
        if kind == "shared_metric_definition":
            return (" net debt " in f" {normalized(question)} "
                    and not re.search(r"\b(?:including|includes|inclusive of) (?:the )?IFRS\s*16", question, re.I))
        return True

    view = {**graph, "observations": [row if available(row.get(basis.FIELD, {}))
                                     else {k: v for k, v in row.items() if k != basis.FIELD}
                                     for row in graph["observations"]]}
    return money.run_agent(function, annual_tool_view(view), source, question, PeriodAwareClient(client), schema)


def annual_tool_view(graph):
    """Expose a single year token to the legacy tool for verified annual alignments."""
    annual = {dim for row in graph["observations"]
              if row.get(basis.FIELD, {}).get("binding_kind") == "retrospective_standard_alignment"
              for dim in row["bindings"].get("period", [])}
    dimensions = []
    for dimension in graph["dimensions"]:
        if dimension["id"] in annual and dimension["kind"] == "period":
            tokens = basis.YEAR.findall(dimension["label"])
            if len(tokens) > 1 and len(set(tokens)) == 1:
                dimension = {**dimension, "label": tokens[0]}
        dimensions.append(dimension)
    return {**graph, "dimensions": dimensions}


class PeriodAwareClient:
    def __init__(self, client):
        self.client = client

    def complete(self, prompt, packet):
        match = re.search(r"\bfrom\s+(\d{4})\s+to\s+(\d{4})\b", packet["question"], re.I)
        if not match:
            return self.client.complete(prompt, packet)
        ordered = [int(match[2]), int(match[1])]
        return self.client.complete(prompt, {**packet, "difference_period_order": ordered})

