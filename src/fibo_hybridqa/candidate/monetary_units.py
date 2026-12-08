"""Recover observations with explicit compact monetary units from verified table anchors."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import re

from ..semantic_linking import payload
from ..table_interpretation import CURRENCIES, build_record, compact, validate
from ..table_partitions import table_partitions

COMPACT_UNIT = re.compile(r"(?<![\w$£€])(US\$|CA\$|AU\$|USD|CAD|AUD|EUR|GBP|[$£€])\s*(bn|[kmb])(?!\w)", re.I)
SCALE = {"k": 1000, "m": 1000000, "b": 1000000000, "bn": 1000000000}
CURRENCY = {"US$": "USD", "CA$": "CAD", "AU$": "AUD", "£": "GBP", "€": "EUR", "$": None}
EXCLUDED = re.compile(r"%|\b(?:per|ratio|percent(?:age)?|basis points?)\b|/", re.I)
LONG_SCALE = {1000: r"\bthousands?\b", 1000000: r"\bmillions?\b", 1000000000: r"\bbillions?\b"}
CELL = re.compile(r"r(\d+)c(\d+)$")
AMOUNT_CURRENCY = re.compile(r"^[\s(+-]*(US\$|CA\$|AU\$|USD|CAD|AUD|EUR|GBP|[£€])", re.I)


def _markers(text):
    return [(SCALE[m[2].lower()], CURRENCY.get(m[1].upper(), m[1].upper())) for m in COMPACT_UNIT.finditer(text)]


def prove_unit(cell_id, unit, locations):
    row, col = map(int, CELL.fullmatch(cell_id).groups())
    if unit["unit_kind"] != "money" or not col:
        return None, "non_monetary_or_label_cell"
    anchors, targets = [], []
    for item in unit["evidence"]:
        key = item["source"]
        placement = CELL.fullmatch(key)
        if not placement:
            continue
        y, x = map(int, placement.groups())
        text = locations[key]["text"].strip()
        if not ((y == row and x == 0) or (y < row and x == col)
                or (key == "r0c0" and COMPACT_UNIT.fullmatch(text.strip("() ")))):
            continue
        marks = _markers(item["quote"])
        if not marks:
            continue
        if EXCLUDED.search(text):
            return None, "rate_or_per_unit_header"
        anchors.append(item)
        targets.extend(_markers(text))
    if not anchors:
        return None, "no_local_compact_unit"
    local_currencies = {code for _, code in targets}
    if len(local_currencies) != 1:
        return None, "conflicting_currency"
    for y in range(row):
        key = f"r{y}c{col}"
        text = locations.get(key, {}).get("text", "")
        if COMPACT_UNIT.fullmatch(text.strip("() ")):
            targets.extend(_markers(text))
    quotes = " ".join(v["quote"] for v in unit["evidence"])
    targets.extend(_markers(quotes))
    factors = {factor for factor, _ in targets}
    factors.update(factor for factor, pattern in LONG_SCALE.items() if re.search(pattern, quotes, re.I))
    if factors != {unit["scale"]}:
        return None, "conflicting_multiplier"
    currencies = {code for _, code in targets if code}
    currencies.update(code for code, pattern in CURRENCIES.items() if re.search(pattern, quotes, re.I))
    if re.search(r"£|\b(?:GBP|pounds sterling)\b", quotes, re.I):
        currencies.add("GBP")
    if len(currencies) > 1:
        return None, "conflicting_currency"
    return {"multiplier": unit["scale"], "currency": next(iter(local_currencies)), "anchors": anchors}, None


def observation_views(record, schema):
    """Return the original observation export, candidate export and repair audit."""
    original, report, _ = build_record(record, schema)
    source = payload(record["source"])
    locations, _ = compact(source)
    interpretation = validate(record["interpretation"], source)
    dimensions = {d["id"]: d for d in interpretation["dimensions"]}
    base = {"context_id": record["context_id"], "observations": original, "partitions": report["partitions"],
            "dimensions": interpretation["dimensions"] + report["inferred_units"] + report["text_metrics"],
            "decompositions": report["decompositions"]}
    errors = defaultdict(set)
    for issue in report["issues"]:
        if issue["severity"] == "error":
            errors[issue["cell_id"]].add(issue["code"])
    candidate_units, events = {}, []
    for cell in interpretation["cells"]:
        cell_id = cell["cell_id"]
        if "unsupported_scale" not in errors[cell_id]:
            if "unknown_unit" in errors[cell_id]:
                events.append({"cell_id": cell_id, "status": "blocked", "reason": "unknown_unit"})
            continue
        if errors[cell_id] != {"unsupported_scale"}:
            events.append({"cell_id": cell_id, "status": "blocked", "reason": "additional_construction_errors"})
            continue
        unit, = [dimensions[i] for i in cell["dimension_ids"] if dimensions[i]["kind"] == "unit"]
        proof, reason = prove_unit(cell_id, unit, locations)
        if proof:
            candidate_units[cell_id] = (unit["id"], proof)
        else:
            events.append({"cell_id": cell_id, "status": "blocked", "reason": reason})
    if not candidate_units:
        return base, base, events

    # Let the existing builder perform all other checks and assemble evidence. Only the proof-approved rows
    # are exposed from this temporary unit-scale-one view, after restoring their verified amounts.
    probe = deepcopy(interpretation)
    used_units = {uid for uid, _ in candidate_units.values()}
    for d in probe["dimensions"]:
        if d["id"] in used_units:
            d["scale"] = 1
    scratch, _, _ = build_record({**record, "interpretation": probe}, schema)
    scratch_by_cell = {o["cell_id"]: o for o in scratch if o["source_type"] == "table_cell"}
    additions = []
    for cell_id, (uid, proof) in candidate_units.items():
        row = scratch_by_cell.get(cell_id)
        if row is None or row["bindings"]["unit"] != [uid]:
            events.append({"cell_id": cell_id, "status": "blocked", "reason": "base_rules_still_reject"})
            continue
        reported = Decimal(row["reported_number"])
        normalized = reported * proof["multiplier"]
        currency = proof["currency"]
        raw_marker = AMOUNT_CURRENCY.match(row["raw_value"])
        raw_currency = raw_marker[1].upper() if raw_marker else None
        observed = {row["currency"], CURRENCY.get(raw_currency, raw_currency)} - {None}
        if observed and observed != {currency}:
            events.append({"cell_id": cell_id, "status": "blocked", "reason": "conflicting_raw_currency"})
            continue
        additions.append({**row, "normalized_value": str(normalized), "normalization_factor": str(proof["multiplier"]),
                          "currency": currency, "status": "source_verified_unit"})
        events.append({"cell_id": cell_id, "status": "recovered", "unit_id": uid, **proof,
                       "reported_number": str(reported), "normalized_value": str(normalized)})
    revised = [*original, *additions]
    return base, {**base, "observations": revised, "partitions": table_partitions(locations, revised)}, events

