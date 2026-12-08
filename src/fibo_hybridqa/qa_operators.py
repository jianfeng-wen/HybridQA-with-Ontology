"""Execute explicit observation queries and retain source evidence for every operand."""
import re
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field
from .scoped_review import Strict


class Selector(Strict):
    metric: str = Field(min_length=1)
    period: str | None = None
    category: str | None = None
    subject: str | None = None
    unit: str | None = None
    scope: str | None = None


class Query(Strict):
    operation: Literal["lookup", "difference", "growth_rate", "sum", "text", "remainder", "ratio", "share", "mean", "list_observations"]
    selectors: list[Selector] = Field(min_length=1)
    relation: Literal["description", "footnote", "scope", "policy"] | None = None
    presentation: Literal["signed", "magnitude"] = "signed"
    result_metric: str | None = None
    value_mode: Literal["normalized","reported"] = "normalized"


def _normalized(value):
    return " ".join(value.casefold().split())


def execute(graph_data, query, *, text_resolver=None):
    """Use normalized values from the observation export of a single context."""
    query = Query.model_validate(query)
    trace = {"context_id":graph_data["context_id"], "query":query.model_dump(), "steps":[],
             "operands":[], "answer":None, "status":"failed", "failure":None}

    def fail(stage, code):
        trace["failure"] = {"stage":stage,"code":code}
        return trace

    length = len(query.selectors)
    if ((query.operation in {"lookup","text"} and length != 1)
        or (query.operation in {"difference","growth_rate","remainder","ratio"} and length != 2)
        or (query.operation in {"sum","share","mean"} and length < 2)
        or ((query.operation == "text") != (query.relation is not None))
        or (query.operation == "text" and query.presentation != "signed")
        or (query.operation == "list_observations" and query.presentation != "signed")
        or ((query.operation == "remainder") != bool(query.result_metric))
        or (query.value_mode == "reported" and (query.operation not in {"lookup","list_observations"}
                                                or query.presentation != "signed"))):
        return fail("query", "invalid_operation_arguments")

    dimensions = {d["id"]:d for d in graph_data["dimensions"]}
    selected = []
    for selector in query.selectors:
        filters = selector.model_dump(exclude_none=True)
        matches = [
            row for row in graph_data["observations"]
            if all(any(_normalized(dimensions[i]["label"]) == _normalized(label)
                       for i in row["bindings"].get(kind, [])) for kind,label in filters.items())
        ]
        trace["steps"].append({"filters":filters,"matched_cells":[r["cell_id"] for r in matches]})
        if len(matches) != 1:
            return fail("retrieval", "no_matching_observation" if not matches else "ambiguous_observation")
        row, = matches
        selected.append(row)
        trace["operands"].append({k:row[k] for k in (
            "id","cell_id","source_id","raw_value","normalized_value","normalization_factor","bindings","evidence"
        )})
        trace["operands"][-1].update(source_type=row.get("source_type","table_cell"),currency=row.get("currency"))
        if row.get("normalization_status") == "reported_only":
            trace["operands"][-1].update(reported_number=row["reported_number"],normalization_status="reported_only")

    value_field = "reported_number" if query.value_mode == "reported" else "normalized_value"
    if query.operation != "text" and any(row.get(value_field) is None for row in selected):
        return fail("calculation","normalization_scale_unknown" if query.value_mode == "normalized" else "reported_number_missing")
    if query.operation == "list_observations":
        listing = graph_data.get("listing")
        if listing and (not listing["complete"] or
                        {r["id"] for r in selected} != set(listing["eligible_observation_ids"])):
            return fail("calculation","incomplete_list_coverage")
        categories = [row["bindings"].get("category",[]) for row in selected]
        if any(len(ids) != 1 for ids in categories) or len({ids[0] for ids in categories}) != length:
            return fail("calculation","list_requires_unique_categories")
        items = []
        for row, ids in zip(selected,categories,strict=True):
            units = row["bindings"].get("unit",[])
            if len(units) != 1:
                return fail("calculation","missing_unit")
            items.append({"category":dimensions[ids[0]]["label"],"value":row[value_field],
                          "unit":dimensions[units[0]]["unit_kind"],"currency":row.get("currency"),
                          "cell_id":row["cell_id"],"source_id":row["source_id"],"observation_id":row["id"],
                          **({"normalization_status":row.get("normalization_status","normalized")}
                             if query.value_mode == "reported" else {})})
        for kind in ("metric","period","unit","subject","scope"):
            if len({tuple(sorted(row["bindings"].get(kind,[]))) for row in selected}) != 1:
                return fail("calculation",f"incompatible_{kind}")
        if len({item["currency"] for item in items}) != 1:
            return fail("calculation","incompatible_currency")
        trace["steps"].append({"operation":"list_observations","count":len(items)})
        trace["answer"] = {"kind":"list","value":items,"unit":items[0]["unit"]}
        if query.value_mode == "reported":
            trace["answer"]["value_mode"] = "reported"
    elif query.operation == "text":
        if text_resolver is not None:
            step, failure, span = text_resolver(selected[0])
            trace["steps"].append(step)
            if failure:
                return fail("evidence", failure)
            trace["answer"] = {"kind":"text","value":span,"unit":None}
            trace["status"] = "answered"
            return trace
        texts = [link for link in selected[0]["text_links"] if link["relation"] == query.relation]
        direct = {link["evidence"]["quote"] for link in texts if link["applicability"] == "direct"}
        if len(direct) != 1:
            return fail("evidence", "ambiguous_text" if len(direct) > 1 else
                        "text_scope_not_direct" if texts else "missing_text_link")
        value = direct.pop()
        trace["steps"].append({"text_evidence":[link for link in texts
                               if link["applicability"] == "direct" and link["evidence"]["quote"] == value]})
        trace["answer"] = {"kind":"text","value":value,"unit":None}
    else:
        if len({row["id"] for row in selected}) != length:
            return fail("calculation", "duplicate_operands")

        def signature(row, kind):
            binding = row["bindings"].get(kind, [])
            if kind == "unit":
                return (row.get("currency"), tuple(sorted((dimensions[i]["unit_kind"], _normalized(dimensions[i]["label"]))
                                    for i in binding)))
            return tuple(sorted(binding))

        required = ["subject","scope"]
        if query.operation != "share":
            required.append("unit")
        if query.operation not in {"remainder","ratio","share"}:
            required.append("metric")
        if query.operation in {"difference","growth_rate","remainder","mean"}:
            required.append("category")
        if query.operation in {"sum","remainder","ratio"}:
            required.append("period")
        for kind in required:
            if len({signature(row,kind) for row in selected}) > 1:
                return fail("calculation", f"incompatible_{kind}")
        if query.operation == "remainder":
            rules = [rule for rule in graph_data.get("decompositions", [])
                     if rule["whole"] == selected[0]["id"] and rule["component"] == selected[1]["id"]
                     and _normalized(rule["result_metric"]) == _normalized(query.result_metric)]
            if len(rules) != 1 or not rules[0]["evidence"]:
                return fail("calculation","unverified_decomposition")
            trace["steps"].append({"decomposition":rules[0]})
        if query.operation == "share":
            numerator = {row["id"] for row in selected[:-1]}
            partitions = [part for part in graph_data.get("partitions", [])
                          if part["whole"] == selected[-1]["id"] and numerator <= set(part["members"])]
            if len(partitions) != 1 or not partitions[0]["evidence"]:
                return fail("calculation","unverified_membership")
            trace["steps"].append({"partition":partitions[0]})
        if query.operation == "mean" and len({signature(row,"period") for row in selected}) != length:
            return fail("calculation","mean_requires_distinct_periods")
        if query.operation == "sum":
            label = lambda row: [dimensions[i]["label"] for i in row["bindings"].get("category",[])]
            if any(not label(row) or re.search(r"\b(?:total|subtotal|net sales)\b", " ".join(label(row)), re.I)
                   for row in selected):
                return fail("calculation", "sum_requires_explicit_detail_categories")
            if len({signature(row,"category") for row in selected}) != length:
                return fail("calculation", "overlapping_categories")
        if query.operation in {"difference","growth_rate"} and signature(selected[0],"period")==signature(selected[1],"period"):
            return fail("calculation","comparison_requires_distinct_periods")
        unit_ids = selected[0]["bindings"].get("unit",[])
        if len(unit_ids) != 1:
            return fail("calculation","missing_unit")
        unit = dimensions[unit_ids[0]]["unit_kind"]
        values = [Decimal(row[value_field]) for row in selected]
        if query.operation == "lookup":
            value = values[0]
        elif query.operation == "sum":
            if unit in {"percent","ratio"}:
                return fail("calculation","non_additive_rate")
            value = sum(values)
        elif query.operation in {"difference","remainder"}:
            value = values[0] - values[1]
            if unit == "percent":
                unit = "percentage_point_fraction"
        elif query.operation == "growth_rate":
            if values[1] <= 0:
                return fail("calculation","nonpositive_growth_baseline")
            with localcontext() as context:
                context.prec = 40
                value = (values[0] - values[1]) / values[1]
            unit = "ratio"
        else:
            numerator, denominator = {
                "ratio": (values[0], values[-1]),
                "share": (sum(values[:-1]), values[-1]),
                "mean": (sum(values), Decimal(length)),
            }[query.operation]
            if denominator == 0:
                return fail("calculation","zero_denominator")
            if query.operation == "share" and not (denominator > 0 and all(x >= 0 for x in values[:-1]) and numerator <= denominator):
                return fail("calculation","invalid_share_range")
            with localcontext() as context:
                context.prec = 40
                value = numerator / denominator
            if query.operation != "mean":
                unit = "ratio"
        formulas = {"lookup":"x0", "sum":"sum(x)", "difference":"x0 - x1", "remainder":"x0 - x1",
                    "growth_rate":"(x0 - x1) / x1","ratio":"x0 / x1",
                    "share":"sum(x[:-1]) / x[-1]","mean":"sum(x) / count(x)"}
        trace["steps"].append({"formula":formulas[query.operation],"values":[str(v) for v in values]})
        if query.presentation == "magnitude":
            trace["steps"].append({"presentation":"magnitude","signed_value":str(value)})
            value = abs(value)
        trace["answer"] = {"kind":"numeric","value":str(value),"unit":unit}
        if query.value_mode == "reported":
            trace["answer"]["value_mode"] = "reported"
            trace["answer"]["normalization_status"] = selected[0].get("normalization_status","normalized")
        if unit == "money" and selected[0].get("currency"):
            trace["answer"]["currency"] = selected[0]["currency"]
    trace["status"] = "answered"
    return trace

