"""Ground two-period comparisons in one report row before asking the planner."""
import re
from collections import defaultdict

from ..observation_retrieval import candidate_graph
from ..table_interpretation import candidate, compact
from .arithmetic import CELL, YEAR, _source_value, location_evidence

COMPARISON = re.compile(r"\b(?:change|difference|increase|decrease|growth)\b", re.I)
EXPLANATION = re.compile(r"\b(?:why|reason|what caused|what drove|what explains)\b", re.I)
SECTION_END = re.compile(r"\s+(?:in relation to|attributable to)\s*:?$", re.I)
GENERIC = set("the a of in to for from during at as was were is between and fiscal year years amount amounts value "
              "values what much percentage percent change difference increase decrease growth net total other".split())
PLURALS = {"assets": "asset", "liabilities": "liability", "revenues": "revenue", "taxes": "tax",
           "receivables": "receivable", "losses": "loss", "expenses": "expense"}


def words(value):
    value = re.sub(r"\bdeferred\s+income\s+tax\b", "deferred tax", value.casefold())
    return tuple(PLURALS.get(word, word) for word in re.findall(r"[a-z0-9]+", value))


def _phrase_spans(label, question):
    size = len(label)
    return [(i, i + size) for i in range(len(question) - size + 1) if question[i:i + size] == label]


def _distinctive(label):
    return {w for w in label if w not in GENERIC and not w.isdigit()}


def _source_rows(source, locations):
    rows, section = {}, None
    for row, width in enumerate(source["table"]["row_lengths"]):
        key = f"r{row}c0"
        raw = locations.get(key, {}).get("text", "").strip()
        if not raw:
            continue
        if raw.endswith(":") and not any(locations.get(f"r{row}c{i}", {}).get("text", "").strip() for i in range(1, width)):
            section = (key, SECTION_END.sub("", raw).strip(" :"))
        else:
            rows[row] = (key, raw, section)
    return rows


def comparison_view(graph, source, question):
    years = set(YEAR.findall(question))
    if len(years) != 2 or not COMPARISON.search(question) or EXPLANATION.search(question):
        return graph, None
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Comparison row belongs to another context")
    tokens = words(question)
    if not _distinctive(tokens):
        return graph, None
    locations, _ = compact(source)
    source_rows = _source_rows(source, locations)
    dims = {d["id"]: d for d in graph["dimensions"]}
    by_row = defaultdict(list)
    for obs in graph["observations"]:
        cell = CELL.fullmatch(obs["cell_id"])
        if cell and int(cell[1]) in source_rows and obs.get("source_type") == "table_cell":
            by_row[int(cell[1])].append((obs, int(cell[2])))
    labels, partial = {}, set()
    for row, (key, raw, section) in source_rows.items():
        entries = by_row.get(row, [])
        if not entries and not any(candidate(locations.get(f"r{row}c{c}", {}).get("text", ""))
                                  for c in range(1, source["table"]["row_lengths"][row])):
            continue
        aliases = {words(raw)}
        if section:
            _, heading = section
            aliases.add(words(raw + " " + heading))
        for obs, _ in entries:
            for axis in ("category", "metric"):
                for dim_id in obs["bindings"][axis]:
                    dim = dims[dim_id]
                    name = words(dim["label"])
                    heading = words(f"{raw} {section[1]}") if section else words(raw)
                    if (any(ev["source"] == key and ev["quote"] in raw for ev in dim.get("evidence", []))
                            and set(name) <= set(heading)):
                        aliases.add(name)
        exact = [span for alias in aliases if _distinctive(alias) for span in _phrase_spans(alias, tokens)]
        if exact:
            labels[row] = exact
        partial_names = aliases if words(raw) == ("total",) else {words(raw)}
        if any(_distinctive(alias) & _distinctive(tokens) for alias in partial_names):
            partial.add(row)

    def metadata(status, choices):
        return {"status": status, "years": sorted(years),
                "candidate_rows": [{"location": source_rows[row][0], "label": source_rows[row][1]} for row in sorted(choices)]}

    if labels:
        spans = [span for values in labels.values() for span in values]
        rows = [r for r, values in labels.items() if any(
            not any(other != span and other[0] <= span[0] and span[1] <= other[1] for other in spans)
            for span in values)]
    elif len(partial) > 1:
        return graph, metadata("ambiguous_comparison_row", partial)
    else:
        return graph, None
    if len(rows) > 1:
        return graph, metadata("ambiguous_comparison_row", rows)
    row, = rows
    pairs = defaultdict(dict)
    for obs, col in by_row[row]:
        period_ids = obs["bindings"]["period"]
        if len(period_ids) != 1 or not col or not _source_value(obs, locations[obs["cell_id"]]):
            continue
        period = dims[period_ids[0]]
        found = set(YEAR.findall(period["label"]))
        if len(found) != 1 or not found <= years:
            continue
        year, = found
        header = [ev["source"] for ev in period.get("evidence", [])
                  if (pos := CELL.fullmatch(ev["source"])) and int(pos[1]) < row and int(pos[2]) == col
                  and ev["quote"] in locations.get(ev["source"], {}).get("text", "")
                  and YEAR.findall(ev["quote"]) == [year]]
        if not header:
            continue
        signature = (obs["currency"], obs["normalization_factor"],
                     *(tuple(obs["bindings"][k]) for k in ("metric", "unit", "subject", "scope", "category")))
        pairs[signature].setdefault(year, []).append((obs, header[-1]))

    usable = [choices for choices in pairs.values() if set(choices) == years and all(len(v) == 1 for v in choices.values())]
    if len(usable) != 1:
        return graph, metadata("comparison_row_operands_unavailable" if not usable else "ambiguous_comparison_period_values", rows)
    chosen, = usable
    ordered = [chosen[year][0] for year in sorted(years)]
    lookup = [{"observation_id": obs["id"]} for obs, _ in ordered]
    key, _, section = source_rows[row]
    keys = [key, *([section[0]] if section else []), *[head for _, head in ordered], *[obs["cell_id"] for obs, _ in ordered]]
    return candidate_graph(graph, lookup), {**metadata("bound", rows), "cells": [obs["cell_id"] for obs, _ in ordered],
                                            "evidence": location_evidence(locations, keys)}

