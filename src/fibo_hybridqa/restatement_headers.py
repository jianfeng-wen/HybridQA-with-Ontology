"""Parse restated headers, then verify their source footnotes and scope."""
from collections import Counter
import re

from . import monetary_feedback as money
from . import narrative_comparability as narrative
from . import reporting_basis_workflow as basis
from .table_interpretation import compact

CONTRACT = {"header_rows": 3, "verify_footnote_id": True,
            "allow_column_only": True, "retain_explicit_bindings": True}
YEAR_TOKEN = re.compile(r"(?<![0-9])(?:19|20)[0-9]{2}(?![0-9])")
MARK = re.compile(r"(?<![a-z])restated(?![a-z])\)?\s*(?:\(([a-z]|\d{1,2})\)|([1-9]\d?(?!\d)))?", re.I)
NOTE = re.compile(r"^\s*(?:\(([a-z]|\d{1,2})\)|([1-9]\d?)(?=\s))\s*", re.I)
COLUMN_NOTE = re.compile(
    r"restated\s+(?:(?:following|upon|after)\s+(?:the\s+)?(?:adoption|application)\s+of\s+IFRS\s*\d{1,2}"
    r"|due to retrospective adoption of new accounting standards)\.?(?:\s+see\s+note\b[^.]*\.?)?",
    re.I,
)


def parse_header(text):
    if re.search(r"\bnot\s+restated\b", text, re.I):
        return None
    marks = list(MARK.finditer(text))
    years = {int(year) for year in YEAR_TOKEN.findall(text)}
    if len(marks) != 1 or len(years) > 1:
        return None
    suffix = marks[0][1] or marks[0][2]
    return {"year": next(iter(years)) if years else None, "footnote_id": suffix.lower() if suffix else None,
            "basis": "restated"}


def candidates(locations, header_rows):
    for key, item in locations.items():
        match = basis.CELL.fullmatch(key)
        if not match or int(match[1]) >= header_rows or int(match[2]) == 0:
            continue
        parsed = parse_header(item["text"])
        if not parsed:
            continue
        row, column = map(int, match.groups())
        year_anchor = key
        if parsed["year"] is None:
            nearby = [(f"r{r}c{column}", locations[f"r{r}c{column}"]["text"].strip()) for r in range(row)
                      if f"r{r}c{column}" in locations]
            found = [(k, int(text)) for k, text in nearby if basis.YEAR.fullmatch(text)]
            if len(found) != 1:
                continue
            year_anchor, parsed["year"] = found[0]
        yield {**parsed, "header": key, "year_anchor": year_anchor, "row": row, "column": column}


def verify(loc, header, policy):
    audit = {**header, "status": "unverified", "paragraph": None, "reason": None}
    if not header["footnote_id"]:
        return {**audit, "reason": "footnote_id_missing"}
    matches = []
    for key, item in loc.items():
        text = item["text"]
        m = NOTE.match(text) if key.startswith("p") else None
        if m and (m[1] or m[2]).lower() == header["footnote_id"]:
            matches.append((key, text[m.end():]))
    if len(matches) != 1:
        return {**audit, "reason": "footnote_not_found" if not matches else "footnote_ambiguous"}
    note, text = matches[0]
    audit["paragraph"] = note
    old = narrative.RETROSPECTIVE.search(text)
    adoption = narrative.ADOPTION.search(text)
    if old and adoption:
        prior_date, effective = narrative.date_of(old), narrative.date_of(adoption)
        if not prior_date or not effective or prior_date.year != header["year"] or not prior_date < effective:
            return {**audit, "reason": "footnote_period_mismatch"}
        current = [(k, narrative.date_of(m)) for k, item in loc.items() if k.startswith("p")
                   and (m := narrative.CURRENT_YEAR.search(item["text"]))]
        current = [(k, date) for k, date in current if date and date.year == prior_date.year + 1 and effective <= date]
        if len(current) != 1:
            return {**audit, "reason": "comparison_period_unverified"}
        current_key, current_date = current[0]
        peers = [k for k, item in loc.items() if (m := basis.CELL.fullmatch(k))
                 and int(m[2]) not in {0, header["column"]} and int(m[1]) < policy["header_rows"]
                 and item["text"].strip() == str(current_date.year)]
        if len(peers) != 1:
            return {**audit, "reason": "comparison_header_unverified"}
        return {**audit, "status": "comparable", "scope": "IFRS 16",
                "current_header": peers[0], "current_paragraph": current_key, "current_year": current_date.year}
    if policy["allow_column_only"] and COLUMN_NOTE.fullmatch(text.strip()):
        years = {int(y) for y in basis.YEAR.findall(text)}
        if years and years != {header["year"]}:
            return {**audit, "reason": "footnote_period_mismatch"}
        return {**audit, "status": "column_verified", "reason": "comparison_scope_unverified"}
    return {**audit, "reason": "footnote_scope_unverified"}


def bind(graph, source, schema):
    policy = schema.get("instance_constraints", {}).get("restatement_headers")
    if policy is None:
        graph, old = narrative.bind(graph, source, schema)
        return graph, old, []
    if not policy["verify_footnote_id"] or not policy["retain_explicit_bindings"]:
        raise ValueError("Restatement requires footnote identity and preserved explicit bindings")
    # The verified header path is the authority for retrospective alignment in this version.
    constraints = schema["instance_constraints"]
    existing = constraints["narrative_comparability"]
    limited = {**schema, "instance_constraints": {**constraints, "narrative_comparability": {
        **existing, "binding_kinds": [kind for kind in existing["binding_kinds"]
                                     if kind != "retrospective_standard_alignment"]}}}
    graph, old = narrative.bind(graph, source, limited)
    loc, _ = compact(source)
    provisional = list(candidates(loc, policy["header_rows"]))
    duplicates = Counter(item["column"] for item in provisional)
    columns = [verify(loc, item, policy) if duplicates[item["column"]] == 1 else
               {**item, "status": "unverified", "paragraph": None, "reason": "competing_headers"}
               for item in provisional]
    dims = {dim["id"]: dim["label"] for dim in graph["dimensions"]}
    grouped = {}
    for row in graph["observations"]:
        pos = basis.CELL.fullmatch(row["cell_id"])
        if row["normalized_value"] is None or pos is None:
            continue
        periods = {int(year) for pid in row["bindings"].get("period", []) for year in YEAR_TOKEN.findall(dims[pid])}
        if len(periods) == 1:
            grouped.setdefault(int(pos[1]), {})[(int(pos[2]), next(iter(periods)))] = row
    bindings, decisions = {}, []
    for item in columns:
        if item["status"] == "unverified":
            continue
        keys = [item["header"], item["year_anchor"], item["paragraph"]]
        comparable = item["status"] == "comparable"
        proposed = {"value": "aligned_standard" if comparable else "restated", "status": "verified",
                    "paragraph": item["paragraph"],
                    "binding_kind": "retrospective_standard_alignment" if comparable else "marked_restatement_column",
                    "footnote_id": item["footnote_id"],
                    "scope": "IFRS 16" if comparable else "marked_column"}
        if comparable:
            keys.extend([item["current_header"], item["current_paragraph"]])
        proposed["evidence"] = narrative.location_evidence(loc, keys)
        for r, records in grouped.items():
            if r <= item["row"]:
                continue
            prior = records.get((item["column"], item["year"]))
            if prior is None:
                continue
            group = [prior]
            if comparable:
                peer_col = int(basis.CELL.fullmatch(item["current_header"])[2])
                peer = records.get((peer_col, item["current_year"]))
                if (peer is None or prior["bindings"].get("metric") != peer["bindings"].get("metric")
                        or not prior["bindings"].get("metric")):
                    continue
                group.append(peer)
            if any(basis.FIELD in row or row["id"] in bindings for row in group):
                continue
            aligned_years = [item["year"], item.get("current_year")]
            bindings.update({row["id"]: {**proposed, "verified_year": aligned_years[index]}
                             for index, row in enumerate(group)})
            decisions.append({**proposed, "cells": [row["cell_id"] for row in group]})
    return {**graph, "observations": [{**row, basis.FIELD: bindings[row["id"]]} if row["id"] in bindings else row
                                    for row in graph["observations"]]}, [*old, *decisions], columns


def prerequisite(graph, source, question, columns):
    if not re.search(r"\b(?:change|difference|compare)\b", question, re.I):
        return None
    rows = narrative.requested_rows(tool_view(graph, all_unique=True), source, question)
    if len(rows) != 2 or not basis.RESTATEMENT_QUESTION.search(question):
        return None
    matching = [candidate for candidate in columns if any(
        int(basis.CELL.fullmatch(row["cell_id"])[2]) == candidate["column"] for row in rows)]
    if len(matching) != 1 or matching[0]["status"] == "comparable":
        return None
    candidate = matching[0]
    loc, _ = compact(source)
    citations = {proof["location"]: proof for proof in money.citation_pack(rows, source)}
    citations.update({proof["location"]: proof for proof in narrative.location_evidence(
        loc, [candidate["header"], candidate["year_anchor"], candidate["paragraph"]])})
    result = {"answer": None, "failure": {"stage": "verification",
              "code": candidate["reason"], "reason": "The restatement header or available note does not verify a common basis for the two periods."},
              "citations": list(citations.values()), "operand_cells": [row["cell_id"] for row in rows]}
    return {"context_id": graph["context_id"], "question": question,
            "workflow_route": "reporting_basis_and_monetary_react",
            "events": [{"action": {"action": "verify_restatement_note", "actor": "runtime"}, "observation": result}],
            "execution": result, "failure": {"stage": "verification", "code": "abstained", "cause": result["failure"]}}


def tool_view(graph, *, all_unique=False):
    """Expose verified integer years while preserving report labels in the saved graph."""
    verified = {}
    for row in graph["observations"]:
        value = row.get(basis.FIELD, {}).get("verified_year")
        if value is not None:
            for key in row["bindings"].get("period", []):
                verified.setdefault(key, set()).add(value)
    dims = []
    for dim in graph["dimensions"]:
        if dim["kind"] == "period":
            years = {int(y) for y in YEAR_TOKEN.findall(dim["label"])}
            if len(years) == 1 and (all_unique or years == verified.get(dim["id"])):
                dim = {**dim, "label": str(next(iter(years)))}
        dims.append(dim)
    return {**graph, "dimensions": dims}


def run_agent(function, graph, source, question, client, schema, columns):
    return prerequisite(graph, source, question, columns) or narrative.run_agent(
        function, tool_view(graph), source, question, client, schema)
