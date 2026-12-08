"""Recover scopes only where the report supplies an independently checkable rule."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import re

from ..schema_workflow import digest
from ..table_interpretation import compact
from .arithmetic import CELL, YEAR, _source_value, location_evidence

SEGMENTS = re.compile(r"\breportable segments?\b", re.I)
NARROW_SEGMENTS = re.compile(r"(?:three\s+)?reportable segments(?:\s*\([^)]*\))?", re.I)
CORPORATE = re.compile(r"^corporate\b.*\b(?:eliminations|other costs)\b", re.I)
TOTAL = re.compile(r"^total(?:\b.*)?$", re.I)
SHIPMENT = re.compile(r"\brevenue by shipment destination\b", re.I)
CUTOFF = re.compile(
    r"\s*\((?P<marker>\d+)\)\s+Transactions with (?P<entity>[A-Za-z0-9][A-Za-z0-9 &.'’-]{0,60}) "
    r"are summarized through (?P<date>[A-Za-z]+\s+\d{1,2},\s*\d{4}), the date after which "
    r"(?P=entity) is no longer considered a related party\.?\s*", re.I,
)


def _dimensions(kind, label, locations, keys, context):
    signature = digest([context, kind, label, keys])[:16]
    evidence = [{"source": key, "quote": locations[key]["text"]} for key in dict.fromkeys(keys)
                if locations[key]["text"].strip()]
    return {"id": "source-scope:" + signature, "kind": kind, "label": label,
            "unit_kind": None, "scale": None, "evidence": evidence}


def _metric_key(label):
    clean = re.sub(r"^total\s+", "", label.strip().casefold())
    return re.sub(r"\s*\(loss\)\s*$", "", clean)


def _subtotal_decisions(graph, source, locations):
    support = [f"p{i}" for i, p in enumerate(source["paragraphs"]) if SEGMENTS.search(p["text"])]
    if not support:
        return []
    observations = {o["cell_id"]: o for o in graph["observations"] if o.get("source_type") == "table_cell"}
    dims = {d["id"]: d for d in graph["dimensions"]}
    labels = {int(m[1]): v["text"].strip() for k, v in locations.items() if (m := CELL.fullmatch(k)) and m[2] == "0"}
    result = []
    for last, label in labels.items():
        if not CORPORATE.search(label) or last + 1 not in labels:
            continue
        total = last + 1
        if labels[total] and not TOTAL.fullmatch(labels[total]):
            continue
        for col in range(1, source["table"]["row_lengths"][total]):
            whole_key = f"r{total}c{col}"
            whole = observations.get(whole_key)
            if whole is None:
                continue
            members = []
            for row in range(last, -1, -1):
                key = f"r{row}c{col}"
                if not locations.get(key, {}).get("text", "").strip():
                    if any(locations.get(f"r{row}c{i}", {}).get("text", "").strip() for i in range(
                            1, source["table"]["row_lengths"][row])):
                        members.clear()
                    break
                if key not in observations or not labels.get(row) or TOTAL.fullmatch(labels[row]):
                    members.clear()
                    break
                members.insert(0, key)
            member_rows = [int(CELL.fullmatch(k)[1]) for k in members]
            if len(members) < 3 or len({labels[r].casefold() for r in member_rows}) != len(members):
                continue
            rows = [observations[k] for k in members]
            if any(row["currency"] != whole["currency"] or row["normalization_factor"] != whole["normalization_factor"]
                   or any(row["bindings"][axis] != whole["bindings"][axis] for axis in ("period", "unit", "subject"))
                   for row in rows):
                continue
            metrics = [tuple(_metric_key(dims[k]["label"]) for k in row["bindings"]["metric"])
                       for row in [*rows, whole]]
            if len(metrics[0]) != 1 or len(set(metrics)) != 1:
                continue
            if not all(_source_value(observations[k], locations[k]) for k in [*members, whole_key]):
                continue
            if sum(Decimal(row["normalized_value"]) for row in rows) != Decimal(whole["normalized_value"]):
                continue
            all_scopes = [dims[k]["label"] for row in [*rows, whole] for k in row["bindings"]["scope"]]
            if any(not NARROW_SEGMENTS.fullmatch(label) for label in all_scopes):
                continue
            label_keys = [f'{key.split("c")[0]}c0' for key in members]
            evidence_keys = [*label_keys, f"r{total}c0", support[0], *members, whole_key]
            result.append({"total": whole, "members": rows, "label_keys": label_keys, "support": support[0],
                           "evidence": location_evidence(locations, evidence_keys)})
    return result


def _cutoffs(source, locations):
    by_key = defaultdict(list)
    for i, source_p in enumerate(source["paragraphs"]):
        if not (match := CUTOFF.fullmatch(source_p["text"])):
            continue
        try:
            end = datetime.strptime(match["date"], "%B %d, %Y").date()
        except ValueError:
            continue
        year = str(end.year)
        anchor = re.compile(rf"\s*{year}\s*\({match['marker']}\)\s*")
        headers = [k for k, v in locations.items() if CELL.fullmatch(k) and anchor.fullmatch(v["text"])]
        if len(headers) == 1:
            col = int(CELL.fullmatch(headers[0])[2])
            if col:
                by_key[col].append({"source": f"p{i}", "year_header": headers[0], "year": year,
                                    "covered_entity": match["entity"], "cutoff_date": end.isoformat()})
    return {col: items[0] for col, items in by_key.items() if len(items) == 1}


def with_source_scopes(graph, source):
    """Bind whole-observation scope and subset qualifiers without conflating the two."""
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Scope source belongs to a different context")
    locations, _ = compact(source)
    dims = {d["id"]: d for d in graph["dimensions"]}
    rows = {o["id"]: dict(o) for o in graph["observations"]}
    events = []
    rollups = []

    def bind(row, axis, label, keys, *, replace=False):
        item = _dimensions(axis, label, locations, keys, graph["context_id"])
        dims[item["id"]] = item
        old = row["bindings"][axis]
        new = [item["id"]] if replace else list(dict.fromkeys([*old, item["id"]]))
        row["bindings"] = {**row["bindings"], axis: new}
        return item

    for decision in _subtotal_decisions(graph, source, locations):
        whole = rows[decision["total"]["id"]]
        headers = [*decision["label_keys"], decision["support"]]
        scope = bind(whole, "scope", "All reportable segments including corporate reconciliation", headers, replace=True)
        if not whole["bindings"]["category"]:
            bind(whole, "category", "Consolidated total", [*headers, whole["cell_id"]], replace=True)
        rollup = {"whole": whole["id"], "members": [x["id"] for x in decision["members"]],
                  "scope_id": scope["id"], "evidence": decision["evidence"]}
        rollups.append(rollup)
        events.append({"kind": "verified_scope_rollup", "cell_id": whole["cell_id"],
                       "member_cells": [x["cell_id"] for x in decision["members"]], **rollup})

    shipping = [f"p{i}" for i, v in enumerate(source["paragraphs"]) if SHIPMENT.search(v["text"])]
    cutoffs = _cutoffs(source, locations)
    cutoff_sources = {x["source"] for x in cutoffs.values()}
    for row in rows.values():
        if row.get("source_type") != "table_cell":
            continue
        if (len(shipping) == 1 and not row["bindings"]["scope"] and row["normalized_value"] is not None
                and any(re.fullmatch(r"revenue[s]?", dims[k]["label"], re.I) for k in row["bindings"]["metric"])):
            scope = bind(row, "scope", "By shipment destination", shipping)
            events.append({"kind": "explicit_shipment_scope", "cell_id": row["cell_id"], "scope_id": scope["id"],
                           "evidence": scope["evidence"]})
        if not cutoffs or not (pos := CELL.fullmatch(row["cell_id"])):
            continue
        cutoff = cutoffs.get(int(pos[2]))
        periods = {y for k in row["bindings"]["period"] for y in YEAR.findall(dims[k]["label"])}
        if (not cutoff or int(pos[1]) <= int(CELL.fullmatch(cutoff["year_header"])[1])
                or periods != {cutoff["year"]}):
            prior_links = row.get("text_links", [])
            retained = [link for link in prior_links if link["evidence"]["source"] not in cutoff_sources]
            if prior_links != retained:
                row["text_links"] = retained
                events.append({"kind": "removed_out_of_scope_cutoff", "cell_id": row["cell_id"],
                               "sources": sorted({link["evidence"]["source"] for link in prior_links
                                                  if link["evidence"]["source"] in cutoff_sources})})
            continue
        if not any(re.search(r"\brelated.party\b", dims[k]["label"], re.I) for k in row["bindings"]["scope"]):
            continue
        evidence = location_evidence(locations, [cutoff["source"], cutoff["year_header"]])
        qualifier = {"kind": "subset_transaction_cutoff", "applicability": "subset",
                     "covered_entity": cutoff["covered_entity"], "cutoff_date": cutoff["cutoff_date"],
                     "period_year": cutoff["year"], "evidence": evidence}
        row["scope_qualifiers"] = [q for q in row.get("scope_qualifiers", [])
                                   if q["kind"] != qualifier["kind"]] + [qualifier]
        row["evidence"] = [*row.get("evidence", []), *[e for e in evidence if e not in row.get("evidence", [])]]
        note = {"source": cutoff["source"], "quote": locations[cutoff["source"]]["text"]}
        row["text_links"] = [link for link in row.get("text_links", []) if link["evidence"]["source"] != note["source"]]
        row["text_links"].append({"cell_ids": [row["cell_id"]], "relation": "footnote", "applicability": "subset",
                                  "evidence": note, "reason": "Source cutoff qualifies transactions with one counterparty."})
        events.append({"kind": "subset_transaction_cutoff", "cell_id": row["cell_id"], "qualifier": qualifier})
    if not events:
        return graph, []
    return {**graph, "dimensions": list(dims.values()), "observations": list(rows.values()),
            **({"scope_rollups": rollups} if rollups else {})}, events

