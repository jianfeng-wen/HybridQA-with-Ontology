"""Merge expanded chunk graphs without dropping provenance or conflicts."""
from copy import deepcopy
import re

import pycountry
from . import sequential_schema_v4 as s
from .entity_resolution_v7 import resolve_entities
from .graph_bindings_v4 import identity_rule
from .graph_identity_v6 import canonicalize_fact_ids
from .matching_policy_v6 import canonical_text


def _evidence_key(item):
    return {
        s.digest(evidence): deepcopy(evidence)
        for evidence in item.get("evidence", [])
    }


def _add_chunk(item, chunk_id):
    item.setdefault("chunk_ids", [])
    if chunk_id not in item["chunk_ids"]:
        item["chunk_ids"].append(chunk_id)


def _merge_source_identities(
    graph,
    source,
    ledger,
    schema=None,
    verifier=None,
    max_verifications=16,
):
    resolution = resolve_entities(
        graph["entities"],
        graph["data_facts"],
        graph["object_facts"],
        source,
        schema or {"classes": []},
        verifier=verifier,
        max_verifications=max_verifications,
    )
    by_id = {entity["id"]: entity for entity in graph["entities"]}
    aliases = {}
    merges = []
    for entity_ids in resolution["clusters"]:
        retained_id = entity_ids[0]
        retained = by_id[retained_id]
        evidence = {
            s.digest(item): item
            for entity_id in entity_ids
            for item in by_id[entity_id].get("evidence", [])
        }
        chunks = list(
            dict.fromkeys(
                chunk_id
                for entity_id in entity_ids
                for chunk_id in by_id[entity_id].get("chunk_ids", [])
            )
        )
        label_variants = sorted(
            {
                by_id[entity_id].get("label", "")
                for entity_id in entity_ids
                if by_id[entity_id].get("label", "") != retained.get("label", "")
            }
        )
        retained["evidence"] = list(evidence.values())
        retained["chunk_ids"] = chunks
        retained["aliases"] = sorted(
            set(retained.get("aliases", []))
            | {entity_id for entity_id in entity_ids if entity_id != retained_id}
        )
        if label_variants:
            retained["label_variants"] = sorted(
                set(retained.get("label_variants", [])) | set(label_variants)
            )
        for entity_id in entity_ids:
            if entity_id != retained_id:
                aliases[entity_id] = retained_id
        merges.append(
            {
                "retained_id": retained_id,
                "merged_ids": entity_ids,
                "class_id": retained["class_id"],
                "retained_label": retained.get("label"),
                "label_variants": label_variants,
                "basis": "entity-resolution-v7 auto merge",
            }
        )
    if not aliases:
        graph["entity_resolution"] = resolution
        ledger["entity_resolution"] = {
            "version": resolution["version"],
            "stats": resolution["stats"],
            "sha256": s.digest(resolution),
            "clusters": [],
        }
        return ledger

    graph["entities"] = [
        entity for entity in graph["entities"] if entity["id"] not in aliases
    ]
    for fact in graph["object_facts"]:
        fact["subject"] = aliases.get(fact["subject"], fact["subject"])
        fact["object"] = aliases.get(fact["object"], fact["object"])
    for fact in graph["data_facts"]:
        fact["subject"] = aliases.get(fact["subject"], fact["subject"])
    canonicalize_fact_ids(graph, source["context_id"])
    ledger["entity_chunks"] = {
        entity["id"]: entity.get("chunk_ids", []) for entity in graph["entities"]
    }
    ledger["object_fact_chunks"] = {
        fact["id"]: fact.get("chunk_ids", []) for fact in graph["object_facts"]
    }
    ledger["data_fact_chunks"] = {
        fact["id"]: fact.get("chunk_ids", []) for fact in graph["data_facts"]
    }
    ledger["entity_aliases"] = aliases
    ledger["identity_merges"] = merges
    ledger["entity_resolution"] = {
        "version": resolution["version"],
        "stats": resolution["stats"],
        "sha256": s.digest(resolution),
        "clusters": resolution["clusters"],
    }
    graph["entity_resolution"] = resolution
    graph.setdefault("identity_normalization", []).append(
        {
            "kind": "cross_chunk_identity_merge",
            "retained_and_merged_ids": merges,
            "sha256": s.digest(merges),
        }
    )
    return ledger


def materialize_primary_key_labels(graph, schema, source, ledger):
    """Promote a source-backed entity label to its declared single string key."""
    properties = {item["id"]: item for item in schema["data_properties"]}
    existing = {
        (fact["subject"], fact["predicate"])
        for fact in graph["data_facts"]
    }
    materialized = []
    for entity in graph["entities"]:
        owner, paths = identity_rule(schema, entity["class_id"])
        if not owner:
            continue
        for path in paths:
            if len(path) != 1:
                continue
            predicate = path[0]
            property_definition = properties.get(predicate)
            if (
                property_definition is None
                or property_definition.get("datatype") != "string"
                or (entity["id"], predicate) in existing
            ):
                continue
            item = {
                "id": "pending:" + entity["id"] + ":" + predicate,
                "subject": entity["id"],
                "predicate": predicate,
                "value": entity.get("label", ""),
                "unit": None,
                "evidence": deepcopy(entity.get("evidence", [])),
                "chunk_ids": deepcopy(entity.get("chunk_ids", [])),
                "materialization": "source_label_to_declared_single_string_primary_key",
            }
            graph["data_facts"].append(item)
            existing.add((entity["id"], predicate))
            materialized.append(
                {
                    "entity_id": entity["id"],
                    "predicate": predicate,
                    "value": item["value"],
                    "basis": item["materialization"],
                }
            )
    if not materialized:
        return ledger
    canonicalize_fact_ids(graph, source["context_id"])
    ledger["data_fact_chunks"] = {
        fact["id"]: fact.get("chunk_ids", []) for fact in graph["data_facts"]
    }
    graph["primary_key_materialization"] = {
        "materialized": materialized,
        "count": len(materialized),
        "sha256": s.digest(materialized),
    }
    return ledger


COUNTRY_ALIASES = {
    "u.s.": "United States",
    "u.s.a.": "United States",
    "usa": "United States",
    "united states of america": "United States",
}


def _country_matches(text):
    folded = " " + re.sub(r"\s+", " ", str(text).casefold()) + " "
    matches = {}
    for alias, canonical in COUNTRY_ALIASES.items():
        if " " + alias + " " in folded:
            matches[canonical.casefold()] = canonical
    for country in pycountry.countries:
        names = {
            getattr(country, "name", ""),
            getattr(country, "official_name", ""),
        }
        for name in names:
            if len(name) < 3:
                continue
            if " " + name.casefold() + " " in folded:
                matches[country.name.casefold()] = country.name
                break
    return list(matches.values())


def _entity_country_contexts(text, label):
    folded_label = canonical_text(label)
    if not folded_label:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+|\n+", str(text))
    matching = [
        sentence
        for sentence in sentences
        if folded_label in canonical_text(sentence)
    ]
    return matching or [text]


def materialize_unique_country_from_evidence(graph, schema, source, ledger):
    """Populate a declared country property only when source evidence is unique."""
    properties = {
        item["id"]: item
        for item in schema["data_properties"]
        if item.get("datatype") == "string"
        and (
            item.get("semantic_role", "").endswith("country")
            or item["id"].endswith("_country")
        )
    }
    if not properties:
        return ledger
    source_text = {
        item["id"]: item.get("text") or item.get("raw_text", "")
        for item in source["table"]["cells"] + source["paragraphs"]
    }
    existing = {
        (fact["subject"], fact["predicate"])
        for fact in graph["data_facts"]
    }
    materialized = []
    for entity in graph["entities"]:
        evidence = list(entity.get("evidence", []))
        evidence += [
            item
            for fact in graph["object_facts"]
            if fact.get("subject") == entity["id"] or fact.get("object") == entity["id"]
            for item in fact.get("evidence", [])
        ]
        for predicate, definition in properties.items():
            domain = definition.get("domain")
            if (
                (entity["id"], predicate) in existing
                or (domain and not s.subclass(entity["class_id"], domain, schema))
            ):
                continue
            found = {}
            for item in evidence:
                if canonical_text(item.get("quote", "")) == canonical_text(
                    entity.get("label", "")
                ):
                    continue
                source_value = source_text.get(item.get("source_id"), "")
                texts = [item.get("quote", "")]
                texts += _entity_country_contexts(
                    source_value, entity.get("label", "")
                )
                for text in texts:
                    for country in _country_matches(text):
                        found[country.casefold()] = (country, item, text)
            if len(found) != 1:
                continue
            country, supporting_evidence, matched_text = next(iter(found.values()))
            quote = supporting_evidence.get("quote", "")
            if not _country_matches(quote):
                quote = _short_country_quote(matched_text, country)
            graph["data_facts"].append(
                {
                    "id": "pending:" + entity["id"] + ":" + predicate,
                    "subject": entity["id"],
                    "predicate": predicate,
                    "value": country,
                    "unit": None,
                    "evidence": [
                        {
                            "source_id": supporting_evidence.get("source_id"),
                            "quote": quote,
                        }
                    ],
                    "chunk_ids": deepcopy(entity.get("chunk_ids", [])),
                    "materialization": "unique_source_country_for_declared_property",
                }
            )
            existing.add((entity["id"], predicate))
            materialized.append(
                {
                    "entity_id": entity["id"],
                    "predicate": predicate,
                    "value": country,
                    "evidence": {
                        "source_id": supporting_evidence.get("source_id"),
                        "quote": quote,
                    },
                }
            )
    if not materialized:
        return ledger
    canonicalize_fact_ids(graph, source["context_id"])
    ledger["data_fact_chunks"] = {
        fact["id"]: fact.get("chunk_ids", []) for fact in graph["data_facts"]
    }
    graph["country_materialization"] = {
        "materialized": materialized,
        "count": len(materialized),
        "sha256": s.digest(materialized),
    }
    return ledger


def _short_country_quote(text, country):
    candidates = [country] + [
        alias for alias, target in COUNTRY_ALIASES.items() if target == country
    ]
    folded = text.casefold()
    positions = []
    for candidate in candidates:
        start = folded.find(candidate.casefold())
        if start >= 0:
            positions.append((start, start + len(candidate)))
    if not positions:
        return text.strip()[:300]
    start, end = min(positions)
    left = max(
        text.rfind(". ", max(0, start - 180), start),
        text.rfind("; ", max(0, start - 180), start),
        text.rfind("\n", max(0, start - 180), start),
    )
    left = 0 if left < 0 else left + 1
    right_candidates = [
        index
        for index in (
            text.find(". ", end, min(len(text), end + 220)),
            text.find("; ", end, min(len(text), end + 220)),
            text.find("\n", end, min(len(text), end + 220)),
        )
        if index >= 0
    ]
    right = min(right_candidates) + 1 if right_candidates else min(len(text), end + 220)
    return text[left:right].strip()[:320]


def merge_chunk_graphs(
    chunk_graphs,
    chunk_ids=None,
    source=None,
    schema=None,
    verifier=None,
    max_verifications=16,
):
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
    if source is not None:
        ledger = _merge_source_identities(
            graph,
            source,
            ledger,
            schema=schema,
            verifier=verifier,
            max_verifications=max_verifications,
        )
    return graph, ledger
