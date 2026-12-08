"""Count detail rows below or above a source-verified relative-change threshold."""
from decimal import Decimal
import operator
import re
from typing import Literal

from pydantic import Field

from ..qa_operators import _normalized
from ..scoped_review import Strict
from ..table_interpretation import candidate, compact, number
from .arithmetic import CELL, _source_value
from .comparison_periods import _pair, _reconcile


class ThresholdCount(Strict):
    action: Literal["threshold_count"]
    metric: str = Field(min_length=1)
    operator: Literal["lt", "le", "gt", "ge"]
    threshold_percent: Decimal = Field(allow_inf_nan=False)


ALIASES = {
    "less than or equal to": "le", "greater than or equal to": "ge",
    "at most": "le", "at least": "ge", "no more than": "le", "no less than": "ge",
    "less than": "lt", "fewer than": "lt", "more than": "gt", "greater than": "gt",
    "below": "lt", "under": "lt", "above": "gt", "over": "gt",
    "<=": "le", ">=": "ge", "<": "lt", ">": "gt", "≤": "le", "≥": "ge",
}
PATTERN = re.compile(
    r"(?<![\w])(" + "|".join(re.escape(k) for k in ALIASES) + r")\s*"
    r"([+−-]?\d+(?:\.\d+)?)\s*(?:%|per\s+cent\b|percent\b)", re.I,
)
COUNT = re.compile(r"\b(?:how many|count|number of)\b", re.I)
CHANGE_REQUEST = re.compile(r"\b(?:changes?|chg|growth|increases?|decreases?|year[- ]over[- ]year|yoy)\b", re.I)
INCLUDE_TOTALS = re.compile(r"\b(?:including|include|with)\s+(?:the\s+)?(?:grand\s+)?totals?\b", re.I)
TOTAL = re.compile(r"^(?:grand\s+total|sub\s*total|total)\b|^(?:合计|总计|小计)", re.I)
OPERATORS = {"lt": operator.lt, "le": operator.le, "gt": operator.gt, "ge": operator.ge}


def threshold_request(question):
    matches = PATTERN.findall(question)
    if COUNT.search(question) and CHANGE_REQUEST.search(question) and len(matches) == 1 and not INCLUDE_TOTALS.search(question):
        symbol, raw = matches[0]
        return {"operator": ALIASES[symbol.casefold()], "threshold_percent": raw.replace("−", "-")}
    return None


def _confirmed_period(row, dimensions, locations, year_headers):
    meta = row.get("comparison_periods") or {}
    if meta.get("status") == "verified":
        endpoints = [meta.get(k) or {} for k in ("comparison", "base")]
        pair = tuple(endpoint.get("year") for endpoint in endpoints)
        if not all(pair) or pair[0] == pair[1]:
            return None
        headers = [endpoint.get("header") for endpoint in endpoints]
        return pair, [h for h, year in zip(headers, pair, strict=True)
                      if h in locations and re.search(rf"\b{re.escape(year)}\b", locations[h]["text"])]
    # A shared period quote can supply direction when amount observations were not materialized.
    if len(year_headers) != 2 or len({year for year, _ in year_headers}) != 2:
        return None
    quotes = []
    for i in row["bindings"].get("period", []):
        for e in dimensions[i].get("evidence", []):
            if e["source"] in locations and e["quote"].strip() and e["quote"] in locations[e["source"]]["text"]:
                pair = _pair(re.sub(r",\s*(?=compared\b)", " ", e["quote"], flags=re.I))
                if pair and set(pair) == {year for year, _ in year_headers}:
                    quotes.append((pair, e["source"]))
    pairs = {pair for pair, _ in quotes}
    if len(pairs) != 1:
        return None
    pair, = pairs
    header_by_year = dict(year_headers)
    row_number = CELL.fullmatch(row["cell_id"])[1]
    amount_cells = [f"r{row_number}c{CELL.fullmatch(header_by_year[year])[2]}" for year in pair]
    if any(key not in locations for key in amount_cells):
        return None
    try:
        values = [number(locations[key]["text"]) for key in amount_cells]
        if not _reconcile(*({"normalized_value": str(value)} for value in values), row, "relative_change"):
            return None
    except (ValueError, ArithmeticError):
        return None
    return pair, [*amount_cells, *(header_by_year[year] for year in pair),
                  *(key for _, key in quotes)]


def execute_threshold_count(view, graph, source, question, action):
    trace = {"answer": None, "failure": None, "operands": [], "steps": [], "citations": []}

    def fail(code, **data):
        trace["failure"] = {"stage": "threshold_count", "code": code, **data}
        return trace

    request = threshold_request(question)
    if graph["context_id"] != source["context_id"] or graph["context_id"] != view["context_id"]:
        return fail("threshold_context_mismatch")
    if (not request or action.operator != request["operator"]
            or action.threshold_percent != Decimal(request["threshold_percent"])):
        return fail("threshold_arguments_do_not_match_question")
    locations, _ = compact(source)
    dims = {d["id"]: d for d in graph["dimensions"]}
    groups = {}
    for obs in graph["observations"]:
        pos = CELL.fullmatch(obs["cell_id"])
        comparison = obs.get("comparison_periods") or {}
        if not pos or not comparison or not any(
            _normalized(dims[i]["label"]) == _normalized(action.metric) for i in obs["bindings"].get("metric", [])
        ):
            continue
        groups.setdefault(int(pos[2]), []).append(obs)
    if len(groups) != 1:
        return fail("threshold_column_ambiguous" if groups else "no_threshold_comparison_column")
    column, seed = next(iter(groups.items()))
    headers = {h for obs in seed for h in obs["comparison_periods"].get("header_locations", [])}
    if not headers or any(h not in locations or not CELL.fullmatch(h) for h in headers):
        return fail("threshold_column_not_source_anchored")
    row_start = max(int(CELL.fullmatch(h)[1]) for h in headers) + 1
    year_headers = [(loc["text"].strip(), key) for key, loc in locations.items()
                    if (pos := CELL.fullmatch(key)) and int(pos[1]) < row_start and 0 < int(pos[2]) < column
                    and re.fullmatch(r"(?:19|20)\d{2}", loc["text"].strip())]
    by_cell = {row["cell_id"]: row for row in graph["observations"]}
    eligible, excluded, missing = [], [], []
    for r, width in enumerate(source["table"]["row_lengths"]):
        if r < row_start or width <= column:
            continue
        label_key, value_key = f"r{r}c0", f"r{r}c{column}"
        label = locations.get(label_key, {}).get("text", "").strip()
        raw = locations.get(value_key, {}).get("text", "")
        has_values = candidate(raw) or any(
            candidate(locations.get(f"r{r}c{c}", {}).get("text", ""))
            for c in range(1, width) if c != column
        )
        if not has_values:
            continue
        if not label:
            return fail("threshold_data_row_has_no_label", cell_id=value_key)
        if TOTAL.search(label):
            excluded.append({"cell_id": value_key, "row_label": label, "reason": "explicit_total"})
        elif value_key not in by_cell:
            missing.append(value_key)
        else:
            eligible.append((label_key, label, by_cell[value_key]))
    if missing:
        return fail("incomplete_threshold_graph", missing_cells=missing)
    if not eligible:
        return fail("no_threshold_detail_rows")
    if len({_normalized(label) for _, label, _ in eligible}) != len(eligible):
        return fail("ambiguous_threshold_row_labels")
    signatures, proofs = set(), {}
    period_pairs = set()
    for _, _, row in eligible:
        meta = row.get("comparison_periods") or {}
        unit = row["bindings"].get("unit", [])
        if (meta.get("kind") != "relative_change"
                or meta.get("basis") != "reported" or len(unit) != 1
                or dims[unit[0]]["unit_kind"] != "percent"
                or row["cell_id"] not in locations or not _source_value(row, locations[row["cell_id"]])):
            return fail("incompatible_threshold_observation", cell_id=row["cell_id"])
        verified = _confirmed_period(row, dims, locations, year_headers)
        if not verified:
            return fail("unverified_threshold_period", cell_id=row["cell_id"])
        pair, proof = verified
        period_pairs.add(pair)
        proofs[row["cell_id"]] = proof
        signatures.add(tuple(tuple(sorted(row["bindings"].get(key, []))) for key in ("scope", "subject")))
    if len(signatures) != 1:
        return fail("mixed_threshold_scope")
    if len(period_pairs) != 1:
        return fail("mixed_threshold_periods")
    expected_pair, = period_pairs
    current_ids = {row["id"] for row in view["observations"]}
    missing_candidates = [row["cell_id"] for _, _, row in eligible if row["id"] not in current_ids]
    if missing_candidates:
        return fail("incomplete_threshold_candidates", missing_cells=missing_candidates,
                    retrieval_selector={"metric": action.metric})
    threshold = action.threshold_percent / Decimal(100)
    details, cited = [], sorted(headers, key=lambda key: tuple(map(int, CELL.fullmatch(key).groups())))
    compare = OPERATORS[action.operator]
    for label_key, label, row in eligible:
        value = Decimal(row["normalized_value"])
        hit = compare(value, threshold)
        details.append({"cell_id": row["cell_id"], "row_label_cell": label_key, "row_label": label,
                        "value": str(value), "matched": hit,
                        "period_reconciliation_locations": proofs[row["cell_id"]]})
        cited.extend(proofs[row["cell_id"]])
        if hit:
            cited.append(label_key)
    trace.update(answer={"kind": "numeric", "value": str(sum(r["matched"] for r in details)), "unit": "count"},
                 operands=[row for _, _, row in eligible],
                 citations=[{"location": key, "quote": locations[key]["text"]} for key in dict.fromkeys(cited)],
                 steps=[{"operation": "threshold_count", "operator": action.operator, "threshold": str(threshold),
                         "comparison_year": expected_pair[0], "base_year": expected_pair[1],
                         "evaluated_rows": details, "excluded_rows": excluded}])
    return trace
