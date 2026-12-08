"""Candidate arithmetic repairs grounded in one financial table's source cells."""
from decimal import Decimal
import re

from ..qa_operators import execute
from ..schema_workflow import digest
from ..table_interpretation import candidate, compact, number

CELL = re.compile(r"r(\d+)c(\d+)$")
YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
REVENUE = re.compile(r"(?:total\s+)?(?:net\s+)?(?:revenues?|sales)", re.I)
TOTAL_REVENUE = re.compile(r"total\s+(?:net\s+)?(?:revenues?|sales)(?:\s*\(\d+\))?", re.I)
ANNUAL = re.compile(r"(?:for the\s+)?(?:fiscal years?|years? ended\s+[a-z]+\s+[0-9]{1,2})[,.]?", re.I)
DETAIL_EXCLUSION = re.compile(r"\b(?:sub\s*total|total|net sales|net revenue|less|eliminations?)\b", re.I)


def location_evidence(locations, keys):
    return [{"source_id": locations[k]["source_id"], "quote": locations[k]["text"]}
            for k in dict.fromkeys(keys) if locations[k]["text"].strip()]


def _source_value(observation, location):
    try:
        return (observation["source_type"] == "table_cell"
                and observation["source_id"] == location["source_id"]
                and observation["raw_value"] == location["text"]
                and number(location["text"]) * Decimal(observation["normalization_factor"])
                == Decimal(observation["normalized_value"]))
    except (ValueError, TypeError, ArithmeticError):
        return False


def with_revenue_partitions(graph, source):
    """Recognize complete contiguous detail rows for explicit revenue totals."""
    if source["context_id"] != graph["context_id"]:
        raise ValueError("Source context differs from graph")
    locations, _ = compact(source)
    dimensions = {d["id"]: d for d in graph["dimensions"]}
    cells = {o["cell_id"]: o for o in graph["observations"] if o["source_type"] == "table_cell"}
    partitions = list(graph.get("partitions", []))
    known = {p["whole"] for p in partitions}
    axes = ("metric", "period", "unit", "subject", "scope")
    for key, whole in cells.items():
        row, column = map(int, CELL.fullmatch(key).groups())
        whole_label = f"r{row}c0"
        if (column == 0 or whole["id"] in known or not TOTAL_REVENUE.fullmatch(locations[whole_label]["text"].strip())):
            continue
        if any(len(whole["bindings"][axis]) != 1 for axis in ("metric", "period", "unit", "category")):
            continue
        metric, = whole["bindings"]["metric"]
        unit, = whole["bindings"]["unit"]
        if not REVENUE.fullmatch(dimensions[metric]["label"].strip()) or dimensions[unit]["unit_kind"] != "money":
            continue
        members = []
        for i in range(row - 1, -1, -1):
            location = locations.get(f"r{i}c{column}", {}).get("text", "").strip()
            if not location:
                stub = locations.get(f"r{i}c0", {}).get("text", "").strip()
                if ((stub and not stub.endswith(":")) or any(
                        candidate(locations[f"r{i}c{other}"]["text"])
                        for other in range(1, source["table"]["row_lengths"][i]))):
                    members.clear()
                break
            if location.endswith(":") and f"r{i}c{column}" not in cells:
                break
            members.append(f"r{i}c{column}")
        members.reverse()
        if len(members) < 2 or any(k not in cells for k in members):
            continue
        labels = [k.split("c")[0] + "c0" for k in members]
        if any(not locations[label]["text"].strip() or locations[label]["text"].rstrip().endswith(":")
               or DETAIL_EXCLUSION.search(locations[label]["text"])
               for label in labels):
            continue
        rows = [cells[k] for k in members]
        if any(any(row["bindings"][axis] != whole["bindings"][axis] for axis in axes)
               or row["currency"] != whole["currency"] or row["normalization_factor"] != whole["normalization_factor"]
               for row in rows):
            continue
        categories = [tuple(row["bindings"]["category"]) for row in [*rows, whole]]
        if any(len(ids) != 1 for ids in categories) or len(set(categories)) != len(categories):
            continue
        if not all(_source_value(cells[k], locations[k]) for k in [*members, key]):
            continue
        amounts = [Decimal(row["normalized_value"]) for row in rows]
        total = Decimal(whole["normalized_value"])
        if min(amounts) < 0 or total <= 0 or sum(amounts) != total:
            continue
        ids = [row["id"] for row in rows]
        partitions.append({"id": "partition:" + digest([whole["id"], ids])[:20],
                           "kind": "source_reconciled_revenue", "whole": whole["id"], "members": ids,
                           "evidence": location_evidence(locations, [*labels, whole_label, *members, key])})
    return {**graph, "partitions": partitions}


def execute_annual_revenue(graph, source, question, query, *, text_resolver=None):
    """Allow explicit sums of the same annual revenue row with validated fiscal-year headers."""
    result = execute(graph, query, text_resolver=text_resolver)
    if (result.get("failure") != {"stage": "calculation", "code": "incompatible_period"}
            or query.operation != "sum" or query.presentation != "signed"
            or not re.search(r"\b(?:total|combined|sum|altogether)\b", question, re.I)):
        return result
    if source["context_id"] != graph["context_id"]:
        raise ValueError("Source context differs from graph")
    locations, _ = compact(source)
    operands = result["operands"]
    positions = [CELL.fullmatch(o["cell_id"]) for o in operands]
    if any(m is None for m in positions):
        return result
    row_indices = {int(m[1]) for m in positions}
    dimensions = {d["id"]: d for d in graph["dimensions"]}
    bindings = [o["bindings"] for o in operands]
    if (len(row_indices) != 1 or any(len(b["period"]) != 1 for b in bindings)
            or any(b["category"] != bindings[0]["category"] for b in bindings)):
        return result
    row, = row_indices
    row_label = f"r{row}c0"
    unit_ids = bindings[0]["unit"]
    if (len(unit_ids) != 1 or dimensions[unit_ids[0]]["unit_kind"] != "money"
            or not REVENUE.fullmatch(locations[row_label]["text"].strip())):
        return result
    years, header_rows, year_keys = [], [], []
    for o, m in zip(operands, positions, strict=True):
        if not _source_value(o, locations[o["cell_id"]]):
            return result
        period = dimensions[o["bindings"]["period"][0]]
        year = YEAR.findall(period["label"])
        if len(year) != 1:
            return result
        column = int(m[2])
        keys = [f"r{i}c{column}" for i in range(min(row, 4))
                if locations.get(f"r{i}c{column}", {}).get("text", "").strip() == year[0]]
        if len(keys) != 1:
            return result
        years.extend(year)
        year_keys.extend(keys)
        header_rows.append(int(CELL.fullmatch(keys[0])[1]))
    ordered_years = sorted(map(int, years))
    if (ordered_years != list(range(ordered_years[0], ordered_years[-1] + 1)) or len(set(header_rows)) != 1
            or set(YEAR.findall(question)) != set(years)):
        return result
    heading = [k for k, v in locations.items() if (m := CELL.fullmatch(k))
               and int(m[1]) < header_rows[0] and ANNUAL.fullmatch(v["text"].strip())]
    if (len(heading) != 1 or int(CELL.fullmatch(heading[0])[2]) > min(int(p[2]) for p in positions)
            or any(re.search(r"\b(?:as of|quarter|months?|weeks?)\b", v["text"], re.I)
                                for k, v in locations.items() if (m := CELL.fullmatch(k))
                                and int(m[1]) <= header_rows[0] and int(m[2]) <= max(int(p[2]) for p in positions))):
        return result
    amount = sum(Decimal(o["normalized_value"]) for o in operands)
    answer = {"kind": "numeric", "value": str(amount), "unit": "money"}
    if operands[0]["currency"]:
        answer["currency"] = operands[0]["currency"]
    step = {"operation": "sum_annual_revenue", "years": years, "formula": "sum(x)",
            "values": [o["normalized_value"] for o in operands],
            "evidence": location_evidence(locations, [*heading, *year_keys, row_label, *[o["cell_id"] for o in operands]])}
    return {**result, "status": "answered", "failure": None, "answer": answer,
            "steps": [*result["steps"], step]}

