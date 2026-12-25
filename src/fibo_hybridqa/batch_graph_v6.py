"""Build one source-grounded graph for a batch, merging only declared complete literal keys."""

from copy import deepcopy
from decimal import Decimal

from . import sequential_schema_v4 as s
from .graph_bindings_v4 import identity_rule, path_values
from .graph_identity_v6 import canonicalize_fact_ids
from .graph_policy_v6 import enrich


def merge(schema, graphs, material, batch_id):
    """Source-local IDs must already be disjoint. Labels never establish cross-source identity."""
    raw = {"entities": [], "object_facts": [], "data_facts": [], "issues": []}
    seen = set()
    source_groups = {}
    for graph in graphs:
        for sid, group in graph.get('temporal_source_groups', {}).items():
            if sid in source_groups and source_groups[sid] != group:
                raise ValueError('Conflicting temporal source row metadata: '+sid)
            source_groups[sid] = group
        for e in graph["entities"]:
            if e["id"] in seen:
                raise ValueError("Duplicate source entity ID; deduplicate input contexts before Build")
            seen.add(e["id"])
        for group, values in raw.items():
            values.extend(deepcopy(graph.get(group, [])))
    data = {p["id"]: p for p in schema["data_properties"]}
    objects = {p["id"]: p for p in schema["object_properties"]}
    by_id = {e["id"]: e for e in raw["entities"]}
    memo = {}

    def signature(eid, seen):
        if eid in seen:
            return None
        if eid in memo:
            return memo[eid]
        e = by_id[eid]
        owner, paths = identity_rule(schema, e["class_id"])
        key = []
        for path in paths:
            values = path_values(raw, eid, path)
            if not values:
                return None
            prop = data.get(path[-1])
            canonical = {}
            for value in values:
                if prop:
                    if prop["datatype"] in ("integer", "decimal"):
                        value = str(Decimal(str(value)).normalize())
                    token = [prop["datatype"], value]
                elif path[-1] in objects and value in by_id:
                    child = signature(value, seen | {eid})
                    if child is None:
                        return None
                    token = ["entity_key", child]
                else:
                    return None
                canonical[s.digest(token)] = token
            if len(canonical) != 1:
                return None
            key.append([path, next(iter(canonical.values()))])
        result = [e["class_id"], owner, key] if key else None
        if result is not None:
            memo[eid] = result
        return result

    index = {}
    remap = {}
    decisions = []
    for e in raw["entities"]:
        found = signature(e["id"], set())
        key = found[-1] if found is not None else []
        identity = found if found is not None else ["source_local", e["id"]]
        eid = "E_" + s.digest(identity)[:24]
        remap[e["id"]] = eid
        decisions.append(
            {
                "source_entity": e["id"],
                "batch_entity": eid,
                "key": key,
                "strategy": "declared_complete_key" if key else "source_local",
            }
        )
        if eid not in index:
            index[eid] = {**e, "id": eid}
        else:
            evidence = {s.digest(r): r for r in index[eid]["evidence"] + e["evidence"]}
            index[eid]["evidence"] = list(evidence.values())
    raw["entities"] = list(index.values())
    for group in ("object_facts", "data_facts"):
        raw[group] = [f for f in raw[group] if not f["id"].startswith("Axiom_")]
        for f in raw[group]:
            f["subject"] = remap[f["subject"]]
            if group == "object_facts":
                f["object"] = remap[f["object"]]
    canonicalize_fact_ids(raw, batch_id)
    checked = s.check_graph(raw, schema, material)
    combined = enrich(schema, checked)
    combined['temporal_source_groups'] = source_groups
    return combined, {
        "version": "batch-key-merge-v1",
        "decisions": decisions,
        "sources": len(graphs),
        "before": len(seen),
        "after": len(index),
    }
