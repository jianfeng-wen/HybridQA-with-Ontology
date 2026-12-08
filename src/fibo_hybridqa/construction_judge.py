"""Propose and verify a narrow repair for explicitly identified gross PPE components."""
from copy import deepcopy
from decimal import Decimal
import re

from .schema_workflow import digest
from .table_interpretation import compact, number, validate

GROSS = re.compile(r"\bgross\b|\bat cost\b", re.I)
PPE = re.compile(r"\bproperty\b.{0,45}\bequipment\b", re.I)
EXCLUDED = re.compile(r"\b(?:total|subtotal|accumulated|depreciation|amortization|amortisation|net|less|impairment)\b",re.I)
UNIT_HEADER = re.compile(r"\bin\s+(?:thousands?|millions?|billions?)\b|\bfinancial year\b",re.I)
METRIC = "Property, plant and equipment at cost"


def _evidence(locations, key):
    return {"source":key,"quote":locations[key]["text"]}


def detect_layout(record):
    source = record["source"]
    locations, _ = compact(source)
    headers = {cell["row"]:cell["raw_text"].strip() for cell in source["table"]["cells"] if cell["column"]==0}
    scopes = [key for key, value in locations.items() if key.startswith("p") and PPE.search(value["text"])]
    if not scopes:
        return None,"no_ppe_scope"
    totals = [row for row,label in headers.items() if GROSS.search(label) and not label.endswith(":")
              and (PPE.search(label) or re.fullmatch(r"total(?:,)? at cost",label,re.I))]
    if len(totals) != 1:
        return None,"gross_subtotal_not_unique"
    total, = totals
    if re.search(r"\b(?:held under|excluding|including|restricted)\b",headers[total],re.I):
        return None,"qualified_gross_scope_requires_review"
    columns = [c["column"] for c in source["table"]["cells"] if c["row"]==total and c["column"]
               and _is_number(c["raw_text"])]
    if not columns:
        return None,"missing_gross_amount"
    rows = []
    for row in range(total-1,-1,-1):
        label = headers.get(row,"")
        if not label or EXCLUDED.search(label) or UNIT_HEADER.search(label):
            break
        if not any(_is_number(locations.get(f"r{row}c{col}",{}).get("text","")) for col in columns):
            break
        rows.insert(0,row)
    if len(rows) < 2:
        return None,"insufficient_contiguous_components"
    evidence_keys = [scopes[0],f"r{total}c0",*[f"r{row}c0" for row in rows]]
    return {"detail_rows":rows,"columns":columns,"gross_row":total,
            "evidence":[_evidence(locations,key) for key in evidence_keys]},None


def _is_number(text):
    try:
        number(text)
        return True
    except ValueError:
        return False


def propose(record):
    layout, reason = detect_layout(record)
    if layout is None:
        return {"status":"no_proposal","reason":reason}
    dimensions = {item["id"]:item for item in record["interpretation"]["dimensions"]}
    cells = {cell["cell_id"]:cell for cell in record["interpretation"]["cells"]}
    locations, _ = compact(record["source"])
    changes = []
    for row in layout["detail_rows"]:
        category = locations[f"r{row}c0"]["text"]
        for col in layout["columns"]:
            key = f"r{row}c{col}"
            cell = cells.get(key)
            if not cell or cell["classification"]!="observation":
                return {"status":"no_proposal","reason":"unavailable_component_observation"}
            bindings = cell["dimension_ids"]
            prior = [i for i in bindings if dimensions[i]["kind"] in {"metric","category"}]
            changes.append({"cell_id":key,"before":bindings,"metric":METRIC,"category":category,
                            "retained_ids":[i for i in bindings if i not in prior]})
    prior_metrics = [{i for i in change["before"] if dimensions[i]["kind"]=="metric"} for change in changes]
    if (len(set.union(*prior_metrics)) == 1
        and all(any(dimensions[i]["kind"]=="category" for i in change["before"]) for change in changes)):
        return {"status":"no_proposal","reason":"components_already_share_a_metric"}
    plan = {"source_sha256":digest(record["source"]),"interpretation_sha256":digest(record["interpretation"]),
            "operation":"group_gross_components","layout":layout,"changes":changes}
    return {"status":"proposed","plan":plan}


def apply(record, plan):
    """Fail closed for unsupported scope, source drift, extra bindings and unreconciled amounts."""
    if plan.get("source_sha256") != digest(record["source"]) or plan.get("interpretation_sha256") != digest(record["interpretation"]):
        raise ValueError("source_or_interpretation_changed")
    source = record["source"]
    locations, _ = compact(source)
    layout, _ = detect_layout(record)
    if plan.get("operation") != "group_gross_components" or not layout or plan.get("layout") != layout:
        raise ValueError("layout_or_evidence_mismatch")
    changes = {item["cell_id"]:item for item in plan["changes"]}
    cols, rows, total = layout["columns"], layout["detail_rows"], layout["gross_row"]
    expected_keys = {f"r{row}c{col}" for row in rows for col in cols}
    if len(changes)!=len(plan["changes"]) or changes.keys()!=expected_keys:
        raise ValueError("component_set_mismatch")
    revised = deepcopy(record)
    interpreted = revised["interpretation"]
    cells = {c["cell_id"]:c for c in interpreted["cells"]}
    dimensions = {d["id"]:d for d in interpreted["dimensions"]}
    checks = []
    for col in cols:
        total_key = f"r{total}c{col}"
        keys = [f"r{row}c{col}" for row in rows]
        values = [number(locations[k]["text"]) for k in keys]
        target = number(locations[total_key]["text"])
        if any(x < 0 for x in values) or sum(values, Decimal(0)) != target:
            raise ValueError("gross_amount_not_reconciled")
        axes = []
        for key in [*keys,total_key]:
            mapping = cells.get(key)
            if not mapping or mapping["classification"] != "observation":
                raise ValueError("source_value_not_observed")
            ids = mapping["dimension_ids"]
            axis = tuple(tuple(sorted(i for i in ids if dimensions[i]["kind"]==kind))
                         for kind in ("period","unit","subject","scope"))
            if len(axis[0])!=1 or len(axis[1])!=1:
                raise ValueError("missing_period_or_unit")
            unit = dimensions[axis[1][0]]
            if unit["unit_kind"]!="money" or unit["scale"] is None:
                raise ValueError("unknown_monetary_unit")
            axes.append(axis)
        if len(set(axes)) != 1:
            raise ValueError("incompatible_period_unit_or_scope")
        checks.append({"component_cells":keys,"gross_total_cell":total_key,
                       "components":[str(x) for x in values],"total":str(target)})
    suffix = digest([record["source"]["context_id"],layout])[:12]
    metric_id = "judge_ppe_cost_"+suffix
    interpreted["dimensions"].append({"id":metric_id,"kind":"metric","label":METRIC,"unit_kind":None,"scale":None,
                                    "evidence":layout["evidence"][:2]})
    audit = []
    for row in rows:
        header = f"r{row}c0"
        category = f"judge_ppe_category_{row}_{suffix}"
        label = locations[header]["text"]
        interpreted["dimensions"].append({"id":category,"kind":"category","label":label,"unit_kind":None,"scale":None,
                                         "evidence":[_evidence(locations,header)]})
        for col in cols:
            key = f"r{row}c{col}"
            cell = cells[key]
            patch = changes[key]
            before = cell["dimension_ids"]
            retained = [i for i in before if dimensions[i]["kind"] not in {"metric","category"}]
            if (patch["before"] != before or patch["retained_ids"] != retained
                or patch["category"] != label or patch["metric"] != METRIC):
                raise ValueError("invalid_binding_patch")
            after = [*retained,metric_id,category]
            cell["dimension_ids"] = after
            audit.append({"cell_id":key,"before":before,"after":after})
    revised["interpretation"] = validate(interpreted,source)
    return revised, {"reconciliations":checks,"applied_changes":audit}

