"""Answer period questions using bound observations and verified table headers."""
import re
from decimal import Decimal
from typing import Literal

from ..qa_operators import Selector, _normalized
from ..query_planner import catalog
from ..schema_workflow import parse
from ..scoped_review import Strict
from ..table_interpretation import compact

YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)|\bFY\s*['’]?\d{2}\b", re.I)
YEAR_QUESTION = re.compile(r"\b(?:which|what)\s+(?:fiscal\s+)?years?\b", re.I)
EXTREMUM = re.compile(r"\b(?:highest|lowest|largest|smallest|greater|larger|higher|lower|least|most)\b", re.I)
PERIOD_LIST = re.compile(
    r"\b(?:are|were)\s+(?:covered|reported|represented|presented|shown)\b"
    r"|\b(?:does|do)\s+(?:the\s+)?(?:table|report|figures)\s+(?:cover|include|span)\b"
    r"|\brecorded\s+for\s*\??\s*$", re.I
)
YEAR_END = re.compile(r"\bwhen\b.*\b(?:fiscal|financial)\s+years?\s+end\b|\b(?:what|which)\s+(?:day|date)\b.*\byear\s+end\b", re.I)
MONTH_DAY = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?:[12][0-9]|3[01]|[1-9])\b", re.I
)
YEAR_ENDED = re.compile(r"\byears?\s+end(?:ed|ing)?\b", re.I)

PROMPT = """Choose the comparable observation series for a question asking which year has the extreme.
Return JSON matching the schema. Select an exact metric and any qualifiers needed to distinguish the
financial series. Copy labels as written in the catalog. Leave period null. Do not choose the winner.
Use max/min for signed values. For a greater loss or an explicitly absolute amount, use magnitude_max;
for the smallest loss or least absolute amount use magnitude_min. Preserve scope and units; if the
catalog cannot distinguish the requested series, set selector and comparison to null."""


class PeriodPlan(Strict):
    selector: Selector | None
    comparison: Literal["max", "min", "magnitude_max", "magnitude_min"] | None


def period_intent(question):
    if YEAR.search(question):
        return None
    if YEAR_END.search(question):
        return "year_end"
    if YEAR_QUESTION.search(question):
        if EXTREMUM.search(question):
            return "period_extremum"
        if PERIOD_LIST.search(question):
            return "period_list"
    return None


def verified_table_quotes(dimensions, locations):
    return [
        {"location": ev["source"], "quote": ev["quote"]}
        for d in dimensions for ev in d.get("evidence", [])
        if ev["source"].startswith("r") and ev["source"] in locations and ev["quote"].strip()
        and ev["quote"] in locations[ev["source"]]["text"]
    ]


def _period_label(dimension, locations):
    tokens = YEAR.findall(dimension["label"])
    if len(tokens) != 1:
        return None
    token, = tokens
    quotes = [q for q in verified_table_quotes([dimension], locations)
              if _normalized(token) in {_normalized(x) for x in YEAR.findall(q["quote"])}]
    return (token, quotes) if quotes else None


def _periods(graph, dimensions):
    ids = {i for row in graph["observations"] for i in row["bindings"].get("period", [])}
    return [d for i, d in dimensions.items() if i in ids]


def answer_period_question(view, full_graph, source, question, client, *, plan=None, include_recovery=False):
    operation = period_intent(question)
    if operation is None:
        return None
    dimensions = {d["id"]: d for d in full_graph["dimensions"]}
    locations, _ = compact(source)
    result = {"question": question, "context_id": full_graph["context_id"], "plan": None,
              "execution": None, "failure": None, "usage": None}
    trace = {"context_id": full_graph["context_id"], "steps": [], "operands": [],
             "citations": [], "answer": None, "status": "failed", "failure": None}
    result["execution"] = trace

    def fail(stage, code, **details):
        result["failure"] = trace["failure"] = {"stage": stage, "code": code, **details}
        return result

    def answer(kind, value, quotes):
        trace["citations"] = list({(q["location"], q["quote"]): q for q in quotes}.values())
        trace["answer"] = {"kind": kind, "value": value, "unit": None}
        trace["status"] = "answered"
        return result

    selected = _periods(view, dimensions)
    available = _periods(full_graph, dimensions)
    if operation in {"period_list", "year_end"}:
        result["plan"] = {"operation": operation}
        if operation == "period_list":
            if not selected or {d["id"] for d in selected} != {d["id"] for d in available}:
                return fail("retrieval", "incomplete_period_coverage")
            labels = [_period_label(d, locations) for d in selected]
            if any(item is None for item in labels):
                return fail("evidence", "unverified_year_label")
            years = list(dict.fromkeys(year for year, _ in labels))
            quotes = [q for _, evidence in labels for q in evidence]
            return answer("text" if len(years) == 1 else "list", years[0] if len(years) == 1 else years, quotes)
        all_dates = {_normalized(m[0]) for q in verified_table_quotes(available, locations)
                     for m in MONTH_DAY.finditer(q["quote"])}
        citations = [q for q in verified_table_quotes(selected, locations)
                     if YEAR_ENDED.search(q["quote"]) and MONTH_DAY.search(q["quote"])]
        if len(all_dates) != 1 or not citations:
            return fail("evidence", "no_common_fiscal_year_end")
        return answer("text", MONTH_DAY.search(citations[0]["quote"])[0], citations)

    if plan is None:
        try:
            raw, result["usage"], finish = client.complete(
                PROMPT, {"question": question, "catalog": catalog(view), "schema": PeriodPlan.model_json_schema()})
        except Exception as exc:
            result["request_error_type"] = type(exc).__name__
            return fail("planning", "model_request_error")
        if finish != "stop":
            return fail("planning", "incomplete_plan")
        try:
            plan = PeriodPlan.model_validate(parse(raw))
        except (TypeError, ValueError):
            return fail("planning", "invalid_period_plan")
    result["plan"] = {"operation": operation, **plan.model_dump()}
    if not plan.selector or not plan.comparison or plan.selector.period is not None:
        return fail("planning", "unbound_period_comparison")
    filters = plan.selector.model_dump(exclude_none=True)
    group = [row for row in full_graph["observations"] if all(
        any(_normalized(dimensions[i]["label"]) == _normalized(label)
            for i in row["bindings"].get(kind, [])) for kind, label in filters.items()
    )]
    if len(group) < 2:
        return fail("retrieval", "insufficient_comparable_periods")
    candidate_ids = {row["id"] for row in view["observations"]}
    missing = [row for row in group if row["id"] not in candidate_ids]
    if missing:
        details = {"missing_cells": [row["cell_id"] for row in missing],
                   "missing_periods": sorted({dimensions[i]["label"] for row in missing
                                              for i in row["bindings"].get("period", [])}),
                   "retrieval_selector": filters} if include_recovery else {}
        return fail("retrieval", "incomplete_comparison_series", **details)
    signatures = {
        (row.get("currency"), tuple(tuple(sorted(row["bindings"].get(k, [])))
                                    for k in ("metric", "unit", "scope", "category", "subject")))
        for row in group
    }
    labels = []
    for row in group:
        ids = row["bindings"].get("period", [])
        if len(ids) != 1 or len(row["bindings"].get("unit", [])) != 1 or row.get("normalized_value") is None:
            return fail("calculation", "unusable_period_or_amount")
        labels.append(_period_label(dimensions[ids[0]], locations))
    if len(signatures) != 1 or any(label is None for label in labels):
        return fail("calculation", "incompatible_period_operands")
    if len({_normalized(label[0]) for label in labels}) != len(group):
        return fail("calculation", "duplicate_comparison_period")
    values = [Decimal(r["normalized_value"]) for r in group]
    if any(not raw.is_finite() for raw in values):
        return fail("calculation", "nonfinite_period_operand")
    scores = [abs(v) for v in values] if plan.comparison.startswith("magnitude") else values
    extreme = max(scores) if plan.comparison.endswith("max") else min(scores)
    trace["operands"] = group
    trace["steps"].append({"comparison": plan.comparison, "values": [str(v) for v in values],
                           "periods": [label[0] for label in labels]})
    if scores.count(extreme) != 1:
        return fail("calculation", "tied_period_extremum")
    winner, evidence = labels[scores.index(extreme)]
    return answer("text", winner, evidence)
