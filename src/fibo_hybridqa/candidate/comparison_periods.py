"""Keep both endpoints of a reported comparison as source-backed graph metadata."""
from decimal import Decimal, ROUND_HALF_UP
from itertools import combinations
import re

from ..table_interpretation import compact, number
from .arithmetic import CELL, YEAR, _source_value, location_evidence

CHANGE = re.compile(r"\b(?:variance|changes?|increase\s*[/ (]+decrease)\b", re.I)
RELATIVE = re.compile(r"%|\bpercent(?:age)?\b", re.I)
POINTS = re.compile(r"\b(?:percentage points?|points?|pts)\b", re.I)
PAIRED = re.compile(r"\b((?:19|20)\d{2})\s+(?:vs\.?|versus|over|compared (?:to|with))\s+((?:19|20)\d{2})\b", re.I)
FROM_TO = re.compile(r"\bfrom\s+((?:19|20)\d{2})\s+to\s+((?:19|20)\d{2})\b", re.I)


def _pair(text):
    if p := PAIRED.search(text):
        return p[1], p[2]
    if p := FROM_TO.search(text):
        return p[2], p[1]
    return None


def _header_columns(locations, first_data):
    values = {}
    for c, value in locations.items():
        if (pos := CELL.fullmatch(c)) and int(pos[1]) < first_data and int(pos[2]) and value["text"].strip():
            values.setdefault(int(pos[2]), []).append((c, value["text"].strip()))
    roles = {col: [(k, t) for k, t in lines if CHANGE.search(t)] for col, lines in values.items()}
    roles = {col: items for col, items in roles.items() if items}

    for col, lines in values.items():
        if not any(text.casefold() == "actual" for _, text in lines):
            continue
        following = values.get(col + 1, [])
        if not any(text.casefold() == "constant" for _, text in following):
            continue
        group = [(k, t) for k, t in [*lines, *following] if CHANGE.search(t) and RELATIVE.search(t)]
        if group:
            roles[col] = [*group, *(x for x in lines if x[1].casefold() == "actual")]
            roles[col + 1] = [*group, *(x for x in following if x[1].casefold() == "constant")]

    for col, lines in values.items():
        # An adjacent explicitly numbered endpoint column can continue a merged comparison heading.
        if col not in roles and col - 1 in roles and any(len(set(YEAR.findall(t))) == 2 for _, t in lines):
            roles[col] = roles[col - 1]
    columns = {}
    for col, role in roles.items():
        lines = list(dict.fromkeys([*values[col], *role]))
        pairs = {p for _, t in lines if (p := _pair(t)) and p[0] != p[1]}
        if not pairs and col - 1 in roles:
            left = values.get(col - 1, [])
            pairs = {p for key, text in left if (p := _pair(text)) and p[0] != p[1]}
            lines.extend((key, text) for key, text in left if _pair(text))
        label = " ".join(t for _, t in role)
        mentioned_years = sorted(set(YEAR.findall(" ".join(t for _, t in values[col]))))
        columns[col] = {"headers": [k for k, _ in dict.fromkeys(lines)], "pairs": sorted(pairs),
                        "unordered": mentioned_years if len(mentioned_years) >= 2 and not pairs else [],
                        "basis": "constant" if re.search(r"\bconstant\b", label, re.I) else "reported",
                        "kind": "percentage_point_change" if POINTS.search(label) else
                                "relative_change" if RELATIVE.search(label) else "absolute_change"}
    return columns


def _period(row, dimensions, locations, pos):
    if len(row["bindings"]["period"]) != 1:
        return None
    key, = row["bindings"]["period"]
    period = dimensions[key]
    years = set(YEAR.findall(period["label"]))
    if len(years) != 1:
        return None
    year, = years
    headers = [ev["source"] for ev in period.get("evidence", [])
               if (p := CELL.fullmatch(ev["source"])) and p[2] == pos[2] and int(p[1]) < int(pos[1])
               and YEAR.findall(ev["quote"]) == [year]
               and ev["quote"] in locations.get(ev["source"], {}).get("text", "")]
    if not headers:
        return None
    return {"year": year, "label": period["label"], "period_id": key, "header": headers[-1]}


def _compatible(first, second, dimensions, kind, reported):
    signature = ("metric", "unit", "subject", "category", "scope")
    axis = [first["bindings"], second["bindings"]]
    if any(axis[0][k] != axis[1][k] for k in signature):
        return False
    kind_source = dimensions[axis[0]["unit"][0]]["unit_kind"] if len(axis[0]["unit"]) == 1 else None
    if any(reported["bindings"][key] and reported["bindings"][key] != axis[0][key]
           for key in ("subject", "category", "scope")):
        return False
    if first["currency"] != second["currency"] or first["normalization_factor"] != second["normalization_factor"]:
        return False
    if kind == "absolute_change":
        return (first["currency"] == reported["currency"]
                and first["normalization_factor"] == reported["normalization_factor"]
                and kind_source in {"money", "count"})
    return kind_source in {"money", "count"} if kind == "relative_change" else kind_source == "percent"


def _reconcile(current, base, reported, kind):
    values = [Decimal(row["normalized_value"]) for row in (current, base, reported)]
    x, y, target = values
    if kind == "absolute_change":
        return x - y == target
    if kind == "relative_change" and y > 0:
        precision = Decimal("0.01").scaleb(number(reported["raw_value"]).as_tuple().exponent)
        return ((x - y) / y).quantize(precision, rounding=ROUND_HALF_UP) == target
    return False


def with_comparison_periods(graph, source):
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Comparison source belongs to a different context")
    loc, _ = compact(source)
    positions = [(row, p) for row in graph["observations"]
                 if row.get("source_type") == "table_cell" and (p := CELL.fullmatch(row["cell_id"]))]
    if not positions:
        return graph, []
    columns = _header_columns(loc, min(int(p[1]) for _, p in positions))
    dims = {d["id"]: d for d in graph["dimensions"]}
    actuals = {}
    for row, pos in positions:
        if int(pos[2]) not in columns and _source_value(row, loc[row["cell_id"]]):
            period = _period(row, dims, loc, pos)
            if period:
                actuals.setdefault(pos[1], []).append((row, period))
    updates, events = {}, []
    for row, pos in positions:
        cell = row["cell_id"]
        column = columns.get(int(pos[2]))
        if column is None:
            continue
        kind = column["kind"]
        record = {"status": "unresolved", "kind": kind, "basis": column["basis"],
                  "comparison": None, "base": None, "reported_value": row["normalized_value"],
                  "header_locations": column["headers"], "unordered_years": column["unordered"],
                  "evidence": location_evidence(loc, [*column["headers"], cell])}
        pairs, reconciled = column["pairs"], []
        candidates = actuals.get(pos[1], [])
        unit = row["bindings"]["unit"]
        output_kind = dims[unit[0]]["unit_kind"] if len(unit) == 1 else None
        valid_output = output_kind in ({"money", "count"} if kind == "absolute_change" else {"percent"})
        if (valid_output and kind != "percentage_point_change" and column["basis"] == "reported"
                and _source_value(row, loc[cell])):
            for a, b in combinations(candidates, 2):
                first, second = sorted((a, b), key=lambda x: x[1]["year"], reverse=True)
                years = (first[1]["year"], second[1]["year"])
                if pairs:
                    if years not in pairs and years[::-1] not in pairs:
                        continue
                    if years not in pairs:
                        first, second = second, first
                elif int(years[0]) - int(years[1]) != 1:
                    continue
                if _compatible(first[0], second[0], dims, kind, row) and _reconcile(first[0], second[0], row, kind):
                    reconciled.append((first, second))
        if len(pairs) == 1 and valid_output:
            current, base = pairs[0]
            record.update(status="verified", method="explicit_ordered_header",
                          comparison={"year": current}, base={"year": base},
                          value_reconciled=len(reconciled) == 1)
        elif not pairs and len(reconciled) == 1 and not column["unordered"]:
            record.update(status="verified", method="observed_values_reconcile", value_reconciled=True)
        else:
            record["reason"] = ("unsupported_unit_or_rate_role" if not valid_output else
                                "constant_basis_requires_ordered_header" if column["basis"] == "constant" else
                                "no_unique_direction_from_source")
        if record["status"] == "verified" and len(reconciled) == 1:
            first, second = reconciled[0]
            record.update(comparison=first[1], base=second[1],
                          operand_cells=[first[0]["cell_id"], second[0]["cell_id"]],
                          evidence=location_evidence(loc, [*column["headers"], first[1]["header"], second[1]["header"],
                                                            first[0]["cell_id"], second[0]["cell_id"], cell]))
        updates[cell] = {**row, "comparison_periods": record}
        events.append({"cell_id": cell, "column": int(pos[2]), **record})
    if not updates:
        return graph, []
    return {**graph, "observations": [updates.get(row["cell_id"], row) for row in graph["observations"]]}, events

