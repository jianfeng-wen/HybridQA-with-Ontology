"""Bind directly evidenced report scope to a named metric row and period."""
from decimal import Decimal
import re

from . import monetary_feedback as money
from . import narrative_comparability as narrative
from . import reporting_basis_workflow as basis
from . import restatement_headers as headers
from .table_interpretation import compact

CONTRACT = {"like_for_like": True, "dated_metric_restatement": True, "match_raw_metric_label": True,
            "require_reported_amounts_for_comparison": True}
PAIR = re.compile(r"\blike[- ]for[- ]like basis\s+to\s+£\s*(\d+(?:\.\d+)?)m\s*"
                  r"\(((?:19|20)\d{2}) restated:\s*£\s*(\d+(?:\.\d+)?)m\)", re.I)
DATED = re.compile(r"^Following the application of IFRS\s*16,\s+(.+?)\s+for the year ended\s+"
                   r"\d{1,2}\s+[a-z]+\s+((?:19|20)\d{2})\s+has been restated\b", re.I)
IMPACTS = re.compile(r"\bIFRS\s*16\b[^.]*?\bimpacts\s+(.+?)\s+within\b[^.]*\.", re.I)


def collect(source, graph):
    loc, _ = compact(source)
    dims = {item["id"]: item["label"] for item in graph["dimensions"]}
    rows = {}
    for row in graph["observations"]:
        number = narrative.row_key(row["cell_id"])
        if number is None or row["normalized_value"] is None or money.FIELD not in row:
            continue
        key = f"r{number}c0"
        label = narrative.normalized(loc.get(key, {}).get("text", ""))
        years = {int(y) for dim in row["bindings"].get("period", []) for y in headers.YEAR_TOKEN.findall(dims[dim])}
        col = int(basis.CELL.fullmatch(row["cell_id"])[2])
        header_years = {int(y) for i in range(min(number, 2)) for y in headers.YEAR_TOKEN.findall(
            loc.get(f"r{i}c{col}", {}).get("text", ""))}
        if label and len(years) == 1 and years == header_years:
            rows.setdefault(label, {}).setdefault(next(iter(years)), []).append((key, row))
    return loc, rows


def proposals(source, graph, policy):
    loc, rows = collect(source, graph)
    paragraphs = [(k, item["text"]) for k, item in loc.items() if k.startswith("p")]
    for paragraph, text in paragraphs:
        dated = DATED.match(text.strip()) if policy["dated_metric_restatement"] else None
        if dated:
            label, year = narrative.normalized(dated[1]), int(dated[2])
            found = rows.get(label, {}).get(year, [])
            if len(found) == 1:
                anchor, row = found[0]
                yield [row], [year], {"value": "restated", "binding_kind": "named_metric_restatement",
                        "paragraph": paragraph, "scope": "IFRS 16", "evidence": narrative.location_evidence(loc, [anchor, paragraph])}
        pair = PAIR.search(text) if policy["like_for_like"] else None
        if not pair:
            continue
        tokens = f"{narrative.normalized(text)} "
        labels = [label for label in rows if tokens.startswith(label + " ")]
        if len(labels) != 1:
            continue
        label = labels[0]
        prior_year = int(pair[2])
        amounts = [Decimal(pair[3]) * 1_000_000, Decimal(pair[1]) * 1_000_000]
        expected_years = [prior_year, prior_year + 1]
        selected = [rows[label].get(year, []) for year in expected_years]
        if any(len(found) != 1 for found in selected):
            continue
        (anchor, old), (other_anchor, current) = [found[0] for found in selected]
        if anchor != other_anchor or old["bindings"]["metric"] != current["bindings"]["metric"]:
            continue
        affected = [key for key, policy_text in paragraphs if (impact := IMPACTS.search(policy_text))
                    and re.search(r"fully retrospective", policy_text, re.I)
                    and f" {label} " in f" {narrative.normalized(impact[1])} "]
        if len(affected) != 1:
            continue
        pair_rows = [old, current]
        if not all(row.get(money.FIELD, {}).get("currency") == "GBP"
                   and row[money.FIELD]["currency_status"] == "verified"
                   and row[money.FIELD]["multiplier_status"] == "verified"
                   and Decimal(row["normalized_value"]) == amount
                   for row, amount in zip(pair_rows, amounts, strict=True)):
            continue
        yield pair_rows, expected_years, {"value": "aligned_standard",
              "binding_kind": "named_metric_like_for_like", "paragraph": paragraph, "scope": "IFRS 16",
              "evidence": narrative.location_evidence(loc, [anchor, affected[0], paragraph])}


def limit_note_links(graph, source, found):
    """Keep direct footnote and scope links within the range of a verified named claim."""
    loc, _ = compact(source)
    dims = {d["id"]: d for d in graph["dimensions"]}
    claims = {claim["paragraph"]: {row["cell_id"] for row in rows}
              for rows, _, claim in found if claim["binding_kind"] == "named_metric_restatement"}
    observations, removed = [], []
    for row in graph["observations"]:
        outside = {p for p, cells in claims.items() if row["cell_id"] not in cells}
        original_links = row.get("text_links", [])
        links = []
        for link in original_links:
            paragraph = link["evidence"]["source"]
            if paragraph in claims and link["relation"] in {"footnote", "scope", "policy"}:
                if paragraph in outside:
                    continue
                link = {**link, "cell_ids": [cell for cell in link["cell_ids"] if cell in claims[paragraph]]}
                if not link["cell_ids"]:
                    continue
            links.append(link)
        scopes = row["bindings"].get("scope", [])
        retained = [dim for dim in scopes if not (
            (anchors := {e["source"] for e in dims[dim].get("evidence", [])}) and anchors <= outside)]
        if links != original_links or retained != scopes:
            affected = outside | {link["evidence"]["source"] for link in original_links
                                  if link not in links and link["evidence"]["source"] in claims}
            removed.append({"cell": row["cell_id"], "paragraphs": sorted(affected),
                            "removed_links": len(original_links) - len(links),
                            "removed_scope_dimensions": sorted(set(scopes) - set(retained))})
            row = {**row, "text_links": links, "bindings": {**row["bindings"], "scope": retained},
                   "evidence": [e for e in row["evidence"] if e["source_id"] not in {
                       loc[p]["source_id"] for p in outside}]}
        observations.append(row)
    return {**graph, "observations": observations}, removed


def bind(graph, source, schema):
    policy = schema.get("instance_constraints", {}).get("narrative_metric_scope")
    if policy is None:
        return graph, []
    if not policy["match_raw_metric_label"] or not policy["require_reported_amounts_for_comparison"]:
        raise ValueError("The metric-scope policy must require exact source labels and amount evidence")
    found = list(proposals(source, graph, policy))
    graph, removed = limit_note_links(graph, source, found)
    overlap = {}
    for rows, _, evidence in found:
        for row in rows:
            overlap.setdefault(row["id"], []).append(evidence)
    bindings, audit = {}, []
    for rows, years, claim in found:
        if any(basis.FIELD in row or len(overlap[row["id"]]) != 1 for row in rows):
            continue
        bindings.update({row["id"]: {**claim, "status": "verified", "verified_year": year}
                         for row, year in zip(rows, years, strict=True)})
        audit.append({**claim, "cells": [row["cell_id"] for row in rows], "years": years,
                      "out_of_scope_links_removed": [item for item in removed if claim["paragraph"] in item["paragraphs"]]})
    return {**graph, "observations": [{**row, basis.FIELD: bindings[row["id"]]} if row["id"] in bindings else row
                                    for row in graph["observations"]]}, audit


def requested_rows(graph, source, question):
    monetary = {**graph, "observations": [row for row in graph["observations"] if money.FIELD in row]}
    # A metric named in the introductory note reference is not necessarily the requested metric.
    target = re.split(r"[,;]\s*(?=(?:what|which|give|calculate)\b)", question, maxsplit=1, flags=re.I)[-1]
    return narrative.requested_rows(headers.tool_view(monetary, all_unique=True), source, target)


def missing_scope(graph, source, question, schema):
    if not schema.get("instance_constraints", {}).get("narrative_metric_scope"):
        return None
    if not re.search(r"\b(?:like[- ]for[- ]like|restatement basis)\b", question, re.I):
        return None
    rows = requested_rows(graph, source, question)
    if not rows or all(row.get(basis.FIELD, {}).get("status") == "verified" for row in rows):
        return None
    loc, _ = compact(source)
    notes = [key for key, item in loc.items() if key.startswith("p") and re.search(r"\brestated\b", item["text"], re.I)
             and ("ifrs 16" in narrative.normalized(item["text"]))]
    if not notes:
        return None
    keys = [key for row in rows for key in (row["cell_id"], f"r{narrative.row_key(row['cell_id'])}c0")]
    keys.extend(notes)
    proof = narrative.location_evidence(loc, keys)
    failure = {"stage": "verification", "code": "metric_scope_unverified",
               "reason": "The retrieved statements do not establish the requested basis for these metric observations."}
    output = {"answer": None, "failure": failure, "citations": proof,
              "operand_cells": [row["cell_id"] for row in rows]}
    return {"context_id": graph["context_id"], "question": question, "execution": output,
            "workflow_route": "reporting_basis_and_monetary_react",
            "events": [{"action": {"action": "verify_metric_scope", "actor": "runtime"}, "observation": output}],
            "failure": {"stage": "verification", "code": "abstained", "cause": failure}}


def run_agent(function, graph, source, question, client, schema, columns):
    blocked = missing_scope(graph, source, question, schema)
    if blocked:
        return blocked
    # A verified pair can answer a matching request even when a generic column marker lacks its own footnote.
    wanted = requested_rows(graph, source, question)
    if len(wanted) == 2 and all(row.get(basis.FIELD, {}).get("binding_kind") == "named_metric_like_for_like"
                                for row in wanted):
        return narrative.run_agent(function, headers.tool_view(graph), source, question, client, schema)
    return headers.run_agent(function, graph, source, question, client, schema, columns)
