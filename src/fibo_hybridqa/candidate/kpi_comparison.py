"""Compare observed actual and target KPI amounts with a verified common reporting basis."""
from decimal import Decimal
import re

from ..qa_operators import Query, execute
from ..table_interpretation import compact
from .arithmetic import CELL, YEAR, _source_value, location_evidence

HEADER = re.compile(r"(?:(?P<before>(?:19|20)\d{2})\s+(?P<role>actual|target)|"
                    r"(?P<reverse>actual|target)\s+(?P<after>(?:19|20)\d{2}))", re.I)
COMPARISON = re.compile(r"\b(?:difference|variance|gap|exceed(?:ed)?|shortfall|how much)\b", re.I)
NON_AMOUNT = re.compile(r"%|\b(?:percent(?:age)?|ratio)\b", re.I)
ORDER = re.compile(r"\b(actual|target)\s+minus\s+(actual|target)\b", re.I)
GUIDANCE = """
Use difference for an absolute gap between the actual and target amounts of the same KPI in one year,
with one precise selector for actual and one for target. Default order is actual minus target for
an actual-versus-target variance. If the question explicitly requests target minus actual, reverse
the order. The execution step checks the common reporting basis and the original column headers.
Keep ratio for questions that request a quotient.
"""


def _header(locations, row, column):
    matches = []
    for y in range(row):
        key = f"r{y}c{column}"
        raw = locations.get(key, {}).get("text", "").strip()
        m = HEADER.fullmatch(raw)
        if m:
            matches.append((y, key, (m["role"] or m["reverse"]).casefold(), m["before"] or m["after"]))
    return matches[-1] if matches else None


def execute_kpi_difference(graph, source, question, query, *, text_resolver=None):
    """Use the normal executor first and extend only same-year actual/target differences."""
    query = Query.model_validate(query)
    result = execute(graph, query, text_resolver=text_resolver)
    if (query.operation != "difference" or result["failure"] != {"stage": "calculation", "code": "incompatible_category"}
            or not all(re.search(rf"\b{role}\b", question, re.I) for role in ("actual", "target"))
            or not (COMPARISON.search(question) or ORDER.search(question)) or NON_AMOUNT.search(question)):
        return result

    def blocked(reason):
        return {**result, "comparison": {"status": "blocked", "reason": reason}}

    if graph["context_id"] != source["context_id"]:
        return blocked("source_context_mismatch")
    left, right = result["operands"]
    dims = {item["id"]: item for item in graph["dimensions"]}
    first, second = left["bindings"], right["bindings"]
    if any(first[k] != second[k] for k in ("metric", "period", "unit", "subject", "scope")):
        return blocked("different_reporting_basis")
    if any(len(first[k]) != 1 for k in ("metric", "period", "unit")):
        return blocked("missing_reporting_basis")
    if (dims[first["unit"][0]]["unit_kind"] != "money"
            or left["currency"] != right["currency"]
            or left["normalization_factor"] != right["normalization_factor"]):
        return blocked("different_amount_unit")
    locations, _ = compact(source)
    positions = [CELL.fullmatch(o["cell_id"]) for o in (left, right)]
    if not all(positions) or positions[0][1] != positions[1][1] or any(m[2] == "0" for m in positions):
        return blocked("operands_not_in_same_table_row")
    row = int(positions[0][1])
    label = f"r{row}c0"
    if not locations.get(label, {}).get("text", "").strip():
        return blocked("missing_kpi_row_label")
    headers = [_header(locations, row, int(m[2])) for m in positions]
    if (not all(headers) or headers[0][0] != headers[1][0]
            or {h[2] for h in headers} != {"actual", "target"}):
        return blocked("missing_actual_target_headers")
    year = headers[0][3]
    if (headers[1][3] != year or YEAR.findall(dims[first["period"][0]]["label"]) != [year]
            or not set(YEAR.findall(question)) <= {year}):
        return blocked("different_reporting_year")
    roles = [header[2] for header in headers]
    order = ORDER.search(question)
    if order and roles != [role.casefold() for role in order.groups()]:
        return blocked("operand_order_disagrees_with_question")
    observations = {o["cell_id"]: o for o in graph["observations"] if o.get("source_type") == "table_cell"}
    for operand, header, position in zip((left, right), headers, positions, strict=True):
        category = operand["bindings"]["category"]
        if (len(category) != 1 or dims[category[0]]["label"].strip().casefold() not in {
                header[2], locations[header[1]]["text"].strip().casefold()}):
            return blocked("category_does_not_match_header")
        for previous_row in range(header[0] + 1, row):
            intervening = observations.get(f"r{previous_row}c{position[2]}")
            if (intervening is None or intervening["bindings"]["category"] != category
                    or intervening["bindings"]["period"] != operand["bindings"]["period"]):
                return blocked("reporting_header_not_contiguous")
        loc = locations.get(operand["cell_id"])
        if loc is None or not _source_value(operand, loc):
            return blocked("amount_disagrees_with_source")
    values = [Decimal(o["normalized_value"]) for o in (left, right)]
    signed = values[0] - values[1]
    amount = abs(signed) if query.presentation == "magnitude" else signed
    evidence = location_evidence(locations, [headers[0][1], headers[1][1], label, left["cell_id"], right["cell_id"]])
    step = {"operation": "same_period_actual_target_difference", "formula": "x0 - x1",
            "year": year, "roles": roles, "values": [str(v) for v in values],
            "signed_value": str(signed), "presentation": query.presentation, "evidence": evidence}
    answer = {"kind": "numeric", "value": str(amount), "unit": "money"}
    if left["currency"]:
        answer["currency"] = left["currency"]
    return {**result, "answer": answer, "status": "answered", "failure": None,
            "comparison": {"status": "applied"}, "steps": [*result["steps"], step]}

