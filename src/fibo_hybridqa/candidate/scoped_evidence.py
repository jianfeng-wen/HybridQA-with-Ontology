"""Verified report passages and typed links to scoped numeric observations."""
import re

from ..judge import observation_selector
from ..observation_retrieval import candidate_graph, tokens
from ..qa_operators import execute
from ..table_interpretation import compact
from .arithmetic import CELL, YEAR, _source_value
from .paragraph_evidence import rank_paragraphs

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")
RECAST = re.compile(r"^as\s+recast$", re.I)
RESTATED = re.compile(r"^\(restated\)\s*\(([a-z0-9]+)\)$", re.I)


def build_scope_links(graph, source):
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Report and graph do not match")
    loc, _ = compact(source)
    dimensions = {d["id"]: d["label"] for d in graph["dimensions"]}
    results = []

    def register(paragraph, role, anchors, regions):
        cells = []
        for row in graph["observations"]:
            key = row["cell_id"]
            pos = CELL.fullmatch(key)
            if not pos or key not in loc or not _source_value(row, loc[key]):
                continue
            r, c = map(int, pos.groups())
            if any(c == col and first < r < last for col, first, last in regions):
                cells.append({"cell_id": key, "selector": observation_selector(row, dimensions)})
        if cells:
            results.append({"binding_id": f"scope:{paragraph}:{role}", "paragraph": paragraph,
                            "quote": loc[paragraph]["text"], "relation": "reporting_basis",
                            "basis": role, "anchors": anchors, "observations": cells})

    widths = source["table"]["row_lengths"]
    recasts = []
    for row, width in enumerate(widths):
        texts = [loc[f"r{row}c{col}"]["text"].strip() for col in range(width)]
        years = YEAR.findall(texts[0]) if texts else []
        if len(years) == 1 and any(re.fullmatch(r"As Previously Reported", t, re.I) for t in texts) and any(
            t.casefold() == "adjustments" for t in texts
        ):
            for col, text in enumerate(texts):
                if RECAST.fullmatch(text):
                    recasts.append((row, col, years[0]))
    if recasts and len({row for row, _, _ in recasts}) == len(recasts):
        years = {year for _, _, year in recasts}
        notes = [p for p, loc_item in loc.items() if p.startswith("p")
                 and re.search(r"following reconciliations?", loc_item["text"], re.I)
                 and re.search(r"effect of the reclassification", loc_item["text"], re.I)
                 and years <= set(YEAR.findall(loc_item["text"]))]
        if len(notes) == 1:
            register(notes[0], "recast", [f"r{r}c{c}" for r, c, _ in recasts],
                     [(c, r, recasts[i + 1][0] if i + 1 < len(recasts) else len(widths))
                      for i, (r, c, _) in enumerate(recasts)])

    for key, item in loc.items():
        pos = CELL.fullmatch(key)
        marker = RESTATED.fullmatch(item["text"].strip())
        if not pos or not marker or int(pos[1]) > 3:
            continue
        row, col = map(int, pos.groups())
        if not any(len(YEAR.findall(loc.get(f"r{r}c{col}", {}).get("text", ""))) == 1 for r in range(row)):
            continue
        notes = [p for p, item in loc.items() if p.startswith("p") and re.match(
            rf"^\s*\({re.escape(marker[1])}\)\s*restated\s+(?:following|upon|after)", item["text"], re.I
        )]
        if len(notes) == 1 and not any(link["binding_id"] == f"scope:{notes[0]}:restated" for link in results):
            other_cols = [k for k, item in loc.items() if k != key and CELL.fullmatch(k)
                          and RESTATED.fullmatch(item["text"].strip())
                          and RESTATED.fullmatch(item["text"].strip())[1].casefold() == marker[1].casefold()]
            if not other_cols:
                register(notes[0], "restated", [key], [(col, row, len(widths))])
    return results


def retrieve_passages(source, links, query, limit):
    ranked = rank_paragraphs(query, source["paragraphs"], limit)
    hits = []
    keys = tokens(query)
    for p in ranked:
        text = p["text"]
        bounds = [0, *(m.end() for m in SENTENCE_END.finditer(text)), len(text)]
        candidates = []
        for start, end in zip(bounds[:-1], bounds[1:], strict=True):
            quote = text[start:end].strip()
            if not quote:
                continue
            offset = text.index(quote, start, end)
            linked = [link for link in links if link["paragraph"] == p["candidate_id"] and quote in link["quote"]]
            candidates.append({"evidence_id": f"{p['candidate_id']}:{offset}", "location": p["candidate_id"],
                               "source_id": p["source_id"], "start": offset, "end": offset + len(quote),
                               "quote": quote, "scope_links": [
                                   {k: link[k] for k in ("binding_id", "basis", "anchors", "relation", "observations")}
                                   for link in linked]})
        candidates.sort(key=lambda c: (-len(keys & tokens(c["quote"])), c["start"]))
        hits.extend(candidates[:2])
    return hits


def verified_excerpt(retrieved, evidence_id, span):
    result = retrieved.get(evidence_id)
    if not result or not span.strip() or result["quote"].count(span) != 1:
        return {"failure": {"code": "span_not_unique_in_observed_evidence"}, "answer": None}
    start = result["start"] + result["quote"].index(span)
    return {"answer": {"kind": "text", "value": span}, "failure": None,
            "span": {"start": start, "end": start + len(span)},
            "citations": [{"location": result["location"], "quote": result["quote"]}]}


def execute_scoped(graph, source, links, opened, binding_id, operation, cells, question):
    def fail(code, **details):
        return {"answer": None, "failure": {"code": code, **details}}

    link = next((link for link in links if link["binding_id"] == binding_id), None)
    if not link or binding_id not in opened:
        return fail("reporting_basis_not_observed")
    eligible = {r["cell_id"]: r["selector"] for r in link["observations"]}
    if len(cells) != (1 if operation == "lookup" else 2) or len(set(cells)) != len(cells):
        return fail("invalid_scoped_operands")
    outside = [key for key in cells if key not in eligible]
    previously_reported = re.search(r"\bas\s+previously\s+reported\b", question, re.I)
    if outside or (previously_reported and link["basis"] in {"recast", "restated"}):
        return fail("incompatible_reporting_basis", rejected_cells=outside,
                    requested_previously_reported=bool(previously_reported), evidence_location=link["paragraph"])
    if operation == "difference" and (years := re.search(r"\bfrom\s+(\d{4})\s+to\s+(\d{4})\b", question, re.I)):
        expected = [[years[2]], [years[1]]]
        if [YEAR.findall(eligible[key].get("period", "")) for key in cells] != expected:
            return fail("comparison_period_order_mismatch")
    view = candidate_graph(graph, [{"observation_id": row["id"]} for row in graph["observations"]
                                  if row["cell_id"] in cells])
    result = execute(view, {"operation": operation, "selectors": [eligible[key] for key in cells]})
    if result["failure"]:
        return {"answer": None, "failure": result["failure"]}
    if [r["cell_id"] for r in result["operands"]] != cells:
        return fail("scoped_selector_did_not_resolve_original_cells")
    loc, _ = compact(source)
    keys = list(dict.fromkeys([link["paragraph"], *link["anchors"], *cells]))
    return {"answer": result["answer"], "failure": None, "steps": result["steps"], "operand_cells": cells,
            "binding_id": binding_id, "basis": link["basis"],
            "citations": [{"location": key, "quote": loc[key]["text"]} for key in keys]}
