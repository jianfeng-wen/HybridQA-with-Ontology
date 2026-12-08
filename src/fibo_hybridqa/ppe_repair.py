"""Apply source-pinned engineering corrections for the two PPE layouts under review."""
from copy import deepcopy
from decimal import Decimal

from .schema_workflow import digest
from .table_interpretation import compact, number


def apply_review(original, review, mode):
    if (digest(original["source"]) != review["source_sha256"]
        or digest(original["interpretation"]) != review["interpretation_sha256"]):
        raise ValueError("Source or interpretation differs from the reviewed PPE version")
    record = deepcopy(original)
    interpretation = record["interpretation"]
    dimensions = {item["id"]:item for item in interpretation["dimensions"]}
    locations, _ = compact(record["source"])
    changes = []
    if mode == "reported_only":
        unit = dimensions[review["unit_id"]]
        if unit["unit_kind"] != "money" or unit["scale"] != review["expected_old_scale"]:
            raise ValueError("Unexpected monetary unit in reviewed record")
        if not any("$" in e["quote"] and e["quote"] in locations[e["source"]]["text"] for e in unit["evidence"]):
            raise ValueError("Missing source currency symbol")
        changes.append({"dimension_id":unit["id"],"before":{"label":unit["label"],"scale":unit["scale"]},
                        "after":{"label":review["monetary_label"],"scale":None},"reason":review["review_note"]})
        unit.update(label=review["monetary_label"],scale=None)
        for dim_id, update in review["labels"].items():
            dimension = dimensions[dim_id]
            keys = update.get("sources") or [update["source"]]
            expected = update["label"].replace(",","").split()
            actual = " ".join(locations[key]["text"] for key in keys).replace(",","").split()
            if expected != actual:
                raise ValueError(f"Source label does not match {dim_id}")
            changes.append({"dimension_id":dim_id,"before":{"label":dimension["label"]},
                            "after":{"label":update["label"]},"source_keys":keys})
            dimension["label"] = update["label"]
        return record, changes

    rows, cols, total = review["detail_rows"], review["year_columns"], review["gross_total_row"]
    proof = review["policy_evidence"]
    if proof["quote"] not in locations[proof["source"]]["text"] or "Gross" not in locations[f"r{total}c0"]["text"]:
        raise ValueError("Missing cost policy or gross total evidence")
    reconciliations = []
    for col in cols:
        keys = [f"r{row}c{col}" for row in rows]
        amounts = [number(locations[key]["text"]) for key in keys]
        total_key = f"r{total}c{col}"
        expected = number(locations[total_key]["text"])
        if sum(amounts,Decimal(0)) != expected:
            raise ValueError("Source component amounts do not reconcile")
        reconciliations.append({"component_cells":keys,"gross_total_cell":total_key,
                                "components":[str(x) for x in amounts],"total":str(expected)})
    metric_id = "reviewed_ppe_cost"
    interpretation["dimensions"].append({
        "id":metric_id,"kind":"metric","label":review["metric_label"],"unit_kind":None,"scale":None,
        "evidence":[proof,{"source":f"r{total}c0","quote":locations[f"r{total}c0"]["text"]}]
    })
    cells = {cell["cell_id"]:cell for cell in interpretation["cells"]}
    for row in rows:
        label = locations[f"r{row}c0"]["text"]
        category = f"reviewed_ppe_category_{row}"
        interpretation["dimensions"].append({"id":category,"kind":"category","label":label,
            "evidence":[{"source":f"r{row}c0","quote":label}],"unit_kind":None,"scale":None})
        for col in cols:
            key = f"r{row}c{col}"
            cell = cells[key]
            before = cell["dimension_ids"]
            metric, = [i for i in before if dimensions[i]["kind"]=="metric"]
            if dimensions[metric]["label"] != label or any(dimensions[i]["kind"]=="category" for i in before):
                raise ValueError("Unexpected asset row bindings")
            after = [i for i in before if i != metric]+[metric_id,category]
            cell["dimension_ids"] = after
            changes.append({"cell_id":key,"before":before,"after":after,"source_keys":[f"r{row}c0",proof["source"]]})
    changes.append({"reconciliations":reconciliations})
    return record, changes

