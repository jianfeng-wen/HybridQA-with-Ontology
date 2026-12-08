"""Recover two recognizable table partitions and verify that their amounts reconcile."""
from decimal import Decimal
import re

from .schema_workflow import digest


def table_partitions(locations, observations):
    cells = {o["cell_id"]:o for o in observations if o.get("source_type") == "table_cell"}
    partitions = []

    def label(key):
        return locations.get(key, {}).get("text","").strip().casefold()

    def register(whole, members, keys, kind):
        if whole not in cells or not members or any(key not in cells for key in members):
            return
        whole_row = cells[whole]
        rows = [cells[key] for key in members]
        if any(row["currency"] != whole_row["currency"] for row in rows):
            return
        if any(row["normalization_factor"] != whole_row["normalization_factor"] for row in rows):
            return
        if any(any(row["bindings"].get(k, []) != whole_row["bindings"].get(k, [])
                   for k in ("subject","scope")) for row in rows):
            return
        matching_axes = ("period",) if kind == "asset_subtotals" else ("metric","category","unit")
        if any(any(row["bindings"][k] != whole_row["bindings"][k] for k in matching_axes) for row in rows):
            return
        if sum(Decimal(row["normalized_value"]) for row in rows) != Decimal(whole_row["normalized_value"]):
            return
        member_ids = [row["id"] for row in rows]
        partitions.append({"id":"partition:" + digest([whole_row["id"],member_ids])[:20],
                           "kind":kind,"whole":whole_row["id"],"members":member_ids,
                           "evidence":[{"source_id":locations[key]["source_id"],"quote":locations[key]["text"]}
                                       for key in dict.fromkeys([*keys,whole,*members])]})

    for key in cells:
        row, col = map(int,re.fullmatch(r"r(\d+)c(\d+)",key).groups())
        if label(f"r{row}c0") == "total assets":
            headers = [f"r{r}c0" for r in range(row-3,row)]
            if [label(h) for h in headers] == ["total current assets","property, plant, and equipment","other noncurrent assets"]:
                register(key,[f"r{r}c{col}" for r in range(row-3,row)],
                         [*headers,f"r{row}c0"],"asset_subtotals")
        if col == 1 and label(f"r{row}c0").rstrip(" .") == "long-term debt":
            headers = [f"r{row-1}c{c}" for c in range(1,6)]
            labels = [label(h) for h in headers]
            if labels == ["total","less than 1 year","1-3 years","3-5 years","after 5 years"]:
                scheduled = [f"r{row}c{c}" for c in range(2,6)]
                for slot in scheduled:
                    if slot not in cells and label(slot).strip("$ ") not in {"–","—","-"}:
                        break
                else:
                    register(key,[slot for slot in scheduled if slot in cells],
                             [*headers, f"r{row}c0", *(slot for slot in scheduled if slot not in cells)],
                             "debt_maturity")
    return partitions

