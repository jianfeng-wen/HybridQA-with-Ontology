"""Merge expanded chunk graphs without dropping provenance or conflicts."""
from copy import deepcopy

from . import sequential_schema_v4 as s


def _evidence_key(item):
    return {
        s.digest(evidence): deepcopy(evidence)
        for evidence in item.get("evidence", [])
    }


def _add_chunk(item, chunk_id):
    item.setdefault("chunk_ids", [])
    if chunk_id not in item["chunk_ids"]:
        item["chunk_ids"].append(chunk_id)


def merge_chunk_graphs(chunk_graphs, chunk_ids=None):
    if not chunk_graphs:
        raise ValueError("At least one chunk graph is required")
    chunk_ids = chunk_ids or ["chunk-" + str(i) for i in range(len(chunk_graphs))]
    if len(chunk_ids) != len(chunk_graphs):
        raise ValueError("chunk_ids must match chunk_graphs")

    entities = {}
    object_facts = {}
    data_facts = {}
    issues = []
    quarantined = []
    unit_issues = []
    identity_normalization = []
    conflicts = []

    for graph, chunk_id in zip(chunk_graphs, chunk_ids):
        for entity in graph.get("entities", []):
            item = entities.get(entity["id"])
            if item is None:
                item = deepcopy(entity)
                entities[entity["id"]] = item
            else:
                if item["class_id"] != entity["class_id"]:
                    conflicts.append({
                        "kind": "entity_class",
                        "item_id": entity["id"],
                        "chunk_id": chunk_id,
                        "retained": item["class_id"],
                        "rejected": entity["class_id"],
                    })
                elif item.get("label") != entity.get("label"):
                    issues.append(
                        "Entity " + entity["id"] + " has multiple source-supported labels: "
                        + repr(item.get("label")) + " / " + repr(entity.get("label"))
                    )
                detail = _evidence_key(entity)
                detail.update(_evidence_key(item))
                item["evidence"] = list(detail.values())
            _add_chunk(item, chunk_id)

        for group, target in (("object_facts", object_facts), ("data_facts", data_facts)):
            for fact in graph.get(group, []):
                item = target.get(fact["id"])
                if item is None:
                    item = deepcopy(fact)
                    target[fact["id"]] = item
                else:
                    left = deepcopy(item)
                    right = deepcopy(fact)
                    for value in (left, right):
                        value.pop("chunk_ids", None)
                        value.pop("evidence", None)
                    if s.digest(left) != s.digest(right):
                        conflicts.append({
                            "kind": group,
                            "item_id": fact["id"],
                            "chunk_id": chunk_id,
                            "retained": left,
                            "rejected": right,
                        })
                    else:
                        detail = _evidence_key(fact)
                        detail.update(_evidence_key(item))
                        item["evidence"] = list(detail.values())
                _add_chunk(item, chunk_id)

        issues.extend(graph.get("issues", []))
        quarantined.extend({**item, "chunk_id": chunk_id}
                           for item in graph.get("quarantined", []))
        unit_issues.extend(graph.get("unit_resolution_issues", []))
        identity_normalization.append({
            "chunk_id": chunk_id,
            "identity_normalization": deepcopy(graph.get("identity_normalization", {})),
        })

    issues.extend(
        "Merge conflict in " + row["kind"] + " " + row["item_id"]
        + " from chunk " + row["chunk_id"]
        for row in conflicts
    )
    graph = {
        "entities": list(entities.values()),
        "object_facts": list(object_facts.values()),
        "data_facts": list(data_facts.values()),
        "issues": list(dict.fromkeys(issues)),
        "quarantined": quarantined,
        "unit_resolution_issues": unit_issues,
        "identity_normalization": identity_normalization,
    }
    ledger = {
        "chunk_ids": list(chunk_ids),
        "entity_chunks": {item_id: item["chunk_ids"] for item_id, item in entities.items()},
        "object_fact_chunks": {item_id: item["chunk_ids"] for item_id, item in object_facts.items()},
        "data_fact_chunks": {item_id: item["chunk_ids"] for item_id, item in data_facts.items()},
        "conflicts": conflicts,
    }
    return graph, ledger
