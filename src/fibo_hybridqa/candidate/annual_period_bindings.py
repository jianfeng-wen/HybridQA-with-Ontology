"""Split merged year dimensions only where individual annual headers locate the observations."""
from collections import Counter, defaultdict
import re

from ..schema_workflow import digest
from ..table_interpretation import compact
from .arithmetic import CELL
from .period_reasoning import MONTH_DAY, YEAR, YEAR_ENDED


ANNUAL_HEADER = re.compile(
    r"(?:(?:fiscal(?:\s+year)?\s+|FY\s*)?(?P<year>(?:19|20)\d{2})|(?P<short>FY\s*['’]?\d{2}))"
    r"(?:\s*(?:\(\d+[a-z]?\)|\*+))*", re.I
)
NON_ACTUAL = re.compile(
    r"\b(?:chg|changes?|variance|adjust(?:ed|ments?)|growth|versus|vs|constant currency|pro forma|as restated)\b",
    re.I,
)
SUBANNUAL = re.compile(r"\b(?:quarters?|interim|(?:three|six|nine|3|6|9)[ -]months?|half[ -]year)\b", re.I)


def with_annual_period_bindings(graph, source, interpretation):
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Period source belongs to a different context")
    locations, _ = compact(source)
    observations = []
    for row in graph["observations"]:
        position = CELL.fullmatch(row["cell_id"])
        if position and row.get("source_type", "table_cell") == "table_cell":
            observations.append((row, int(position[1]), int(position[2])))
    if not observations:
        return graph, []
    declared = [int(pos[1]) for cell in interpretation["cells"] if cell["classification"] == "observation"
                and (pos := CELL.fullmatch(cell["cell_id"]))]
    first_data = min([r for _, r, _ in observations] + declared)
    headers = defaultdict(list)
    all_headers = []
    for cell, loc in locations.items():
        if (pos := CELL.fullmatch(cell)) and int(pos[1]) < first_data and loc["text"].strip():
            headers[int(pos[2])].append((cell, loc["text"]))
            all_headers.append((cell, loc["text"]))

    subannual = any(SUBANNUAL.search(text) for _, text in all_headers)
    candidates, excluded = {}, {}
    for col in {col for _, _, col in observations if col}:
        items = headers[col]
        if subannual:
            excluded[col] = "subannual_header"
            continue
        if any(NON_ACTUAL.search(text) for _, text in items):
            excluded[col] = "comparison_or_adjustment_header"
            continue
        matches = [(cell, text, m["year"] or m["short"]) for cell, text in items
                   if (m := ANNUAL_HEADER.fullmatch(text.strip()))]
        if len(matches) == 1 and not any(
            YEAR.search(text) and cell != matches[0][0] for cell, text in items
        ):
            candidates[col] = matches[0]
        else:
            excluded[col] = "no_unique_annual_header"
    counts = Counter(year.casefold() for _, _, year in candidates.values())
    for col, (_, _, year) in list(candidates.items()):
        if counts[year.casefold()] != 1:
            excluded[col] = "year_repeated_in_actual_columns"
            del candidates[col]

    dimensions = {d["id"]: d for d in graph["dimensions"]}
    bound_cols = defaultdict(set)
    for row, _, col in observations:
        for dim_id in row["bindings"].get("period", []):
            bound_cols[dim_id].add(col)
    common = [(cell, text) for cell, text in all_headers if YEAR_ENDED.search(text) and not YEAR.search(text)]
    annual_start = min((int(CELL.fullmatch(cell)[1]) for cell, _, _ in candidates.values()), default=0)
    common = [(cell, text) for cell, text in common if int(CELL.fullmatch(cell)[1]) < annual_start]
    if len(common) == 1:
        cell, heading = common[0]
        pos = CELL.fullmatch(cell)
        following = f"r{int(pos[1]) + 1}c{pos[2]}"
        continuation = locations.get(following, {}).get("text", "")
        if int(pos[1]) + 1 < annual_start and not MONTH_DAY.search(heading) and MONTH_DAY.search(continuation):
            if not YEAR.search(continuation):
                common.append((following, continuation))
    else:
        common = []

    shared, conflicts = set(), {}
    common_cells = {cell for cell, _ in common}
    for dim_id, cols in bound_cols.items():
        peers = cols & candidates.keys()
        if len(peers) < 2:
            continue
        dim = dimensions[dim_id]
        header_rows = {CELL.fullmatch(candidates[col][0])[1] for col in peers}
        if len(header_rows) != 1:
            conflicts[dim_id] = "annual_headers_on_different_rows"
            continue
        evidence_cells = {e["source"] for e in dim.get("evidence", []) if e["source"] in locations
                          and e["quote"].strip() and e["quote"] in locations[e["source"]]["text"]}
        peer_cells = {candidates[col][0] for col in peers}
        years_in_label = YEAR.findall(dim["label"])
        if len(years_in_label) != 1 and (len(evidence_cells & peer_cells) >= 2 or evidence_cells & common_cells):
            shared.add(dim_id)
        elif len(years_in_label) == 1:
            conflicts[dim_id] = "existing_specific_period_conflicts_with_header"
        else:
            conflicts[dim_id] = "no_shared_annual_header_evidence"

    updates, events = {}, []
    for row, _, col in observations:
        period = row["bindings"].get("period", [])
        if col in excluded and (excluded[col] != "no_unique_annual_header" or set(period) & shared):
            events.append({"cell_id": row["cell_id"], "status": "retained", "reason": excluded[col],
                           "old_period_ids": period})
        elif col in candidates and len(period) == 1 and period[0] in conflicts:
            events.append({"cell_id": row["cell_id"], "status": "retained", "reason": conflicts[period[0]],
                           "old_period_ids": period})
        if len(period) != 1 or period[0] not in shared or col not in candidates:
            continue
        cell, quote, year = candidates[col]
        evidence = [{"source": cell, "quote": quote}, *[
            {"source": key, "quote": text} for key, text in common
        ]]
        known = [d["id"] for d in dimensions.values() if d["kind"] == "period"
                 and YEAR.findall(d["label"]) == [year]
                 and {"source": cell, "quote": quote} in d.get("evidence", [])]
        dim_id = known[0] if len(known) == 1 else "annual_period:" + digest([cell, year])[:16]
        if dim_id not in dimensions:
            dimensions[dim_id] = {"id": dim_id, "kind": "period", "label": year, "evidence": evidence,
                                  "unit_kind": None, "scale": None}
        else:
            dim = dimensions[dim_id]
            dimensions[dim_id] = {**dim, "evidence": [*dim["evidence"], *(e for e in evidence if e not in dim["evidence"])]}
        updates[row["id"]] = {**row, "bindings": {**row["bindings"], "period": [dim_id]}}
        events.append({"cell_id": row["cell_id"], "status": "rebound", "old_period_ids": period,
                       "new_period_id": dim_id, "year": year, "evidence": evidence})
    if not updates:
        return graph, events
    return {**graph, "dimensions": list(dimensions.values()),
            "observations": [updates.get(row["id"], row) for row in graph["observations"]]}, events
