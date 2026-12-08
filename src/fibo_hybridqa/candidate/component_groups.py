"""Ground component labels in source-verified, contiguous financial totals."""
import re

from pydantic import Field
from typing import Literal

from ..scoped_review import Strict
from ..table_interpretation import compact, number
from .arithmetic import YEAR


class ListComponents(Strict):
    action: Literal["list_components"]
    group_id: str = Field(min_length=1)


REQUEST = re.compile(r"\b(?:what|which)\s+are\s+the\s+(?:components|items|categories|types)\b", re.I)
TOTAL = re.compile(r"^(?:grand\s+total|total|subtotal|net)\b", re.I)
RECONCILIATION = re.compile(r"^reconciliation\b", re.I)


def _words(value):
    return " ".join(re.findall(r"[\w]+", value.casefold()))


def with_component_groups(graph, source):
    if graph["context_id"] != source["context_id"]:
        raise ValueError("Component source does not match the graph")
    if not graph["observations"]:
        return graph
    loc, _ = compact(source)
    widths = source["table"]["row_lengths"]
    labels = [loc.get(f"r{row}c0", {}).get("text", "").strip() for row in range(len(widths))]

    def value(cell):
        text = loc.get(cell, {}).get("text", "")
        if "%" in text:
            return None
        try:
            return number(text)
        except (ValueError, ArithmeticError):
            return None

    annual = {}
    for r, width in enumerate(widths[:4]):
        for c in range(1, width):
            years = YEAR.findall(loc[f"r{r}c{c}"]["text"])
            if len(years) == 1:
                annual.setdefault(c, (years[0], f"r{r}c{c}"))
    if len({year for year, _ in annual.values()}) < 2:
        return graph
    data_rows = {r for r, label in enumerate(labels) if label and any(
        int(annual[c][1].split("c")[0][1:]) < r and value(f"r{r}c{c}") is not None for c in annual
    )}
    groups = []
    for total in sorted(data_rows):
        start = total
        while start - 1 in data_rows:
            start -= 1
        section = start - 1
        if (not TOTAL.search(labels[total])
                and (section < 0 or not RECONCILIATION.search(labels[section]))):
            continue
        matches = []
        for begin in range(start, total - 1):
            complete = []
            for c, (_, header) in annual.items():
                keys = [f"r{r}c{c}" for r in range(begin, total + 1)]
                values = [value(k) for k in keys]
                if all(v is not None for v in values):
                    complete.append((sum(values[:-1]) == values[-1], [header, *keys]))
            if complete and all(ok for ok, _ in complete):
                matches.append((begin, [cell for _, keys in complete for cell in keys]))
        if len(matches) != 1:
            continue
        begin, proof = matches[0]
        anchors = [{"location": f"r{total}c0", "quote": labels[total]}] if len(_words(labels[total]).split()) >= 2 else []
        if section >= 0 and RECONCILIATION.search(labels[section]):
            anchors.append({"location": f"r{section}c0", "quote": labels[section]})
        if _words(labels[total]) in {"total", "subtotal"} and begin == min(data_rows):
            anchors.extend({"location": f"p{i}", "quote": paragraph["text"].strip()}
                           for i, paragraph in enumerate(source["paragraphs"][:4])
                           if 3 <= len(paragraph["text"].split()) <= 10 and "\n" not in paragraph["text"])
        if not anchors:
            continue
        members = [{"location": f"r{r}c0", "quote": labels[r]} for r in range(begin, total)]
        if len({_words(m["quote"]) for m in members}) != len(members):
            continue
        groups.append({"id": f"components_r{total}", "anchors": anchors, "members": members,
                       "total_cell": f"r{total}c0", "reconciliation": [
                           {"location": key, "quote": loc[key]["text"]} for key in dict.fromkeys(proof)
                       ]})
    return {**graph, "component_groups": groups} if groups else graph


def question_groups(graph, question):
    if not REQUEST.search(question):
        return []
    words = " " + _words(question) + " "
    return [g for g in graph.get("component_groups", []) if any(
        " " + re.sub(r"^\d+\s+", "", _words(anchor["quote"])) + " " in words for anchor in g["anchors"]
    )]


def execute_components(groups, group_id):
    trace = {"answer": None, "failure": None, "operands": [], "steps": [], "citations": []}
    if len(groups) != 1 or groups[0]["id"] != group_id:
        trace["failure"] = {"stage": "component_list", "code": "component_group_not_unique"}
        return trace
    group, = groups
    trace.update(answer={"kind": "list", "value": [r["quote"] for r in group["members"]], "unit": None},
                 steps=[{"operation": "list_components", **group}],
                 citations=[*group["members"], *group["anchors"], *group["reconciliation"]])
    return trace
