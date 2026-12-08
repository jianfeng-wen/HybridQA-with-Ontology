"""Nine public operator families from Appendix B, implemented over JSON graphs.

Return contracts are local JSON records, not the authors' unavailable Python classes.
"""
import json
from pathlib import Path

from . import core
from .slots import extract_runtime_slots


def _graph(graph):
    return json.loads(Path(graph).read_text(encoding="utf-8")) if isinstance(graph, (str, Path)) else graph


def _rows(value):
    return value["entities"] if isinstance(value, dict) and "entities" in value else value


def lookup_entities(graph, *, entity_types=None, entity_ids=None, primary_key=None, property_filters=None,
                    name_query=None, text_query=None, fuzzy=True, top_k=None, min_score=0.0):
    graph = _graph(graph)
    types = entity_types or sorted({node["type"] for node in graph["entities"]})
    rows = []
    for kind in types:
        rows.extend(core.lookup_entities(graph, kind, entity_ids=entity_ids, primary_key=primary_key,
            property_filters=property_filters, name_query=name_query, text_query=text_query,
            fuzzy=fuzzy, min_score=min_score))
    # For multi-type lookups, rank globally rather than taking a per-type top-k.
    if name_query is not None or text_query is not None:
        all_graph = {"entities": [{**row, "type": "__all"} for row in rows]}
        ranked = core.lookup_entities(all_graph, "__all", name_query=name_query, text_query=text_query,
                                      fuzzy=fuzzy, top_k=top_k, min_score=min_score)
        ids = [row["id"] for row in ranked]
        index = {row["id"]: row for row in rows}
        rows = [index[eid] for eid in ids]
    elif top_k is not None:
        rows = rows[:top_k]
    return {"entities": rows}


def traverse_relations(graph, *, start_entity_ids, relation_types=None, direction="outgoing", max_hops=1,
                       include_starting_entities=True):
    graph = _graph(graph)
    if direction not in ("outgoing", "incoming", "both") or type(max_hops) is not int or not 1 <= max_hops <= 20:
        raise ValueError("Invalid traversal direction/hop budget")
    frontier, seen, edges = set(start_entity_ids), set(start_entity_ids), {}
    reached = set(frontier) if include_starting_entities else set()
    for _ in range(max_hops):
        following = set()
        for edge in graph["relations"]:
            if relation_types is not None and edge["type"] not in relation_types:
                continue
            if direction in ("outgoing", "both") and edge["source"] in frontier:
                following.add(edge["target"])
                edges[(edge["source"], edge["target"], edge["type"])] = edge
            if direction in ("incoming", "both") and edge["target"] in frontier:
                following.add(edge["source"])
                edges[(edge["source"], edge["target"], edge["type"])] = edge
        reached |= following
        frontier = following - seen
        seen |= following
    return {"entities": [n for n in graph["entities"] if n["id"] in reached], "relations": list(edges.values())}


def project_properties(entities, *, property_names, missing_value=None):
    return [{"id": n["id"], "type": n["type"], **{p: n["properties"].get(p, missing_value) for p in property_names}}
            for n in _rows(entities)]


def filter_categorical(entities, *, conditions):
    rows = _rows(entities)
    for condition in conditions:
        rows = core.filter_categorical(rows, **condition)
    return {"entities": rows}


filter_property_categorical = filter_categorical


def filter_numeric(entities, *, conditions):
    rows = _rows(entities)
    for condition in conditions:
        rows = core.filter_numeric(rows, **condition)
    return {"entities": rows}


def filter_set_overlap(entities, *, conditions):
    rows = _rows(entities)
    for condition in conditions:
        rows = core.filter_set_overlap(rows, **condition)
    return {"entities": rows}


def filter_relation_connected(graph, entities, *, conditions):
    graph, rows = _graph(graph), _rows(entities)
    for condition in conditions:
        relation_types = condition.get("relation_types") or [condition["relation"]]
        anchors = set(condition["anchor_ids"])
        direction = condition.get("direction", "outgoing")
        matching = set()
        for edge in graph["relations"]:
            if edge["type"] not in relation_types:
                continue
            if direction in ("outgoing", "both") and edge["target"] in anchors:
                matching.add(edge["source"])
            if direction in ("incoming", "both") and edge["source"] in anchors:
                matching.add(edge["target"])
        rows = [row for row in rows if (row["id"] in matching) != condition.get("exclude", False)]
    return {"entities": rows}


def aggregate_values(items, *, request):
    return {"value": core.aggregate_values(_rows(items), **request)}
