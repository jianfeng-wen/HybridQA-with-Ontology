"""Evidence-grounded entity candidate generation and conservative merging."""
from collections import defaultdict
from copy import deepcopy
import re
import unicodedata

from rapidfuzz import fuzz

from .graph_bindings_v4 import identity_rule, path_values
from .matching_policy_v6 import canonical_text


def source_uri_map(source):
    """Map source ids to their explicit wiki identities."""
    uris = {}
    for cell in source["table"]["cells"]:
        links = {
            str(link).strip()
            for link in cell.get("links", [])
            if str(link).strip()
        }
        if links:
            uris[cell["id"]] = links
    for paragraph in source["paragraphs"]:
        link = paragraph.get("wiki_id") or paragraph.get("source_uid")
        if isinstance(link, str) and link.startswith("/wiki/"):
            uris[paragraph["id"]] = {link}
    return uris


def _base_label(value):
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"\s*\([^)]*\)\s*$", "", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return canonical_text(text)


def _acronym(value):
    words = [
        word
        for word in _base_label(value).split()
        if word not in {"fc", "afc", "sc", "club", "football"}
    ]
    return "".join(word[0] for word in words if word)


def _entity_uris(entity, uri_map):
    result = set()
    for evidence in entity.get("evidence", []):
        result.update(uri_map.get(evidence.get("source_id"), set()))
    return result


def _entity_keys(entity, data_facts, schema):
    try:
        owner, paths = identity_rule(schema, entity["class_id"])
    except KeyError:
        return None, None
    values = []
    for path in paths:
        found = path_values({"object_facts": [], "data_facts": data_facts}, entity["id"], path)
        if len(found) == 1:
            values.append(("/".join(path), next(iter(found))))
        else:
            return owner, None
    return owner, tuple(values) if paths and len(values) == len(paths) else None


def _alias_values(entity, data_facts):
    aliases = {_base_label(entity.get("label", ""))}
    for fact in data_facts:
        if fact.get("subject") != entity["id"]:
            continue
        predicate = str(fact.get("predicate", "")).casefold()
        if any(
            marker in predicate
            for marker in ("alias", "alternative_name", "former_name", "name_usage")
        ):
            value = _base_label(fact.get("value", ""))
            if value:
                aliases.add(value)
    return aliases


def _neighbors(entity_id, object_facts):
    result = set()
    for fact in object_facts:
        if fact.get("subject") == entity_id:
            result.add(("out", fact.get("predicate"), fact.get("object")))
        if fact.get("object") == entity_id:
            result.add(("in", fact.get("predicate"), fact.get("subject")))
    return result


def _context_conflicts(left_id, right_id, data_facts):
    conflict_predicates = {
        "country",
        "birth_date",
        "date_of_birth",
        "founding_year",
        "inception",
    }
    values = defaultdict(lambda: defaultdict(set))
    for fact in data_facts:
        predicate = str(fact.get("predicate", "")).casefold()
        if fact.get("subject") in (left_id, right_id) and any(
            marker in predicate for marker in conflict_predicates
        ):
            values[fact["subject"]][predicate].add(
                canonical_text(fact.get("value", ""))
            )
    conflicts = []
    for predicate in set(values[left_id]) & set(values[right_id]):
        left = values[left_id][predicate]
        right = values[right_id][predicate]
        if left and right and left != right:
            conflicts.append(
                {"predicate": predicate, "left": sorted(left), "right": sorted(right)}
            )
    return conflicts


def _pair_features(left, right, data_facts, object_facts, uri_map, schema):
    left_uri = _entity_uris(left, uri_map)
    right_uri = _entity_uris(right, uri_map)
    left_key = _entity_keys(left, data_facts, schema)[1]
    right_key = _entity_keys(right, data_facts, schema)[1]
    left_alias = _alias_values(left, data_facts)
    right_alias = _alias_values(right, data_facts)
    left_neighbors = _neighbors(left["id"], object_facts)
    right_neighbors = _neighbors(right["id"], object_facts)
    neighbor_union = left_neighbors | right_neighbors
    label_similarity = fuzz.token_set_ratio(
        _base_label(left.get("label")), _base_label(right.get("label"))
    ) / 100
    base_similarity = fuzz.ratio(
        _base_label(left.get("label")), _base_label(right.get("label"))
    ) / 100
    aliases_overlap = bool(left_alias & right_alias)
    return {
        "same_uri": bool(left_uri and right_uri and left_uri == right_uri),
        "conflicting_uri": bool(
            left_uri and right_uri and not (left_uri & right_uri)
        ),
        "shared_uri": sorted(left_uri & right_uri),
        "same_primary_key": bool(
            left_key and right_key and left_key == right_key
        ),
        "conflicting_primary_key": bool(
            left_key and right_key and left_key != right_key
        ),
        "aliases_overlap": aliases_overlap,
        "label_similarity": round(max(label_similarity, base_similarity), 4),
        "acronym_match": bool(
            _acronym(left.get("label"))
            and _acronym(left.get("label")) == _acronym(right.get("label"))
        ),
        "shared_neighbor_count": len(left_neighbors & right_neighbors),
        "neighbor_jaccard": round(
            len(left_neighbors & right_neighbors) / len(neighbor_union), 4
        )
        if neighbor_union
        else 0,
        "context_conflicts": _context_conflicts(
            left["id"], right["id"], data_facts
        ),
    }


def _decide(features, verifier=None):
    if features["conflicting_primary_key"]:
        return "different", "conflicting primary keys"
    if features["context_conflicts"]:
        return "different", "conflicting source-backed context values"
    if features["conflicting_uri"] and not features["same_primary_key"]:
        return "different", "different source identities without a shared primary key"
    if features["same_uri"]:
        return "same", "same class and exact wiki URI"
    if features["same_primary_key"]:
        return "same", "same class and exact declared primary key"
    if verifier is not None:
        checked = verifier(features)
        decision = checked.get("decision")
        if decision in ("same", "different", "unknown"):
            return decision, checked.get("reason", "external verifier")
    if features["aliases_overlap"] and features["shared_neighbor_count"]:
        return "unknown", "shared alias and graph context require verification"
    if features["label_similarity"] >= 0.92:
        return "unknown", "high lexical similarity is candidate evidence only"
    if features["acronym_match"] and features["shared_neighbor_count"]:
        return "unknown", "acronym and shared graph context require verification"
    return "different", "insufficient evidence for identity"


def _candidate_pairs(
    entities, uri_map, data_facts, schema, fuzzy_threshold, max_candidates
):
    by_class = defaultdict(list)
    for entity in entities:
        by_class[entity["class_id"]].append(entity)
    pairs = set()
    for class_id, rows in by_class.items():
        row_by_id = {entity["id"]: entity for entity in rows}
        local = defaultdict(lambda: defaultdict(set))
        for entity in rows:
            for uri in _entity_uris(entity, uri_map):
                local["uri"][uri].add(entity["id"])
            key = _entity_keys(entity, data_facts, schema)[1]
            if key is not None:
                local["primary_key"][key].add(entity["id"])
            for alias in _alias_values(entity, data_facts):
                local["alias"][alias].add(entity["id"])
                local["block"][alias[:3]].add(entity["id"])
        for groups in local.values():
            for members in groups.values():
                if 1 < len(members) <= max_candidates:
                    ordered = sorted(members)
                    for index, left in enumerate(ordered):
                        for right in ordered[index + 1 :]:
                            pairs.add((left, right))
        if len(rows) <= 64:
            ordered = sorted(entity["id"] for entity in rows)
            for index, left in enumerate(ordered):
                for right in ordered[index + 1 :]:
                    left_entity = row_by_id[left]
                    right_entity = row_by_id[right]
                    similarity = fuzz.token_set_ratio(
                        _base_label(left_entity.get("label")),
                        _base_label(right_entity.get("label")),
                    ) / 100
                    aliases_overlap = bool(
                        _alias_values(left_entity, data_facts)
                        & _alias_values(right_entity, data_facts)
                    )
                    if similarity >= fuzzy_threshold or aliases_overlap:
                        pairs.add((left, right))
    ids = {entity["id"] for entity in entities}
    if pairs:
        return sorted(pair for pair in pairs if pair[0] in ids and pair[1] in ids)
    return []


def _can_union(left, right, cluster_uris, cluster_keys):
    left_uris = cluster_uris[left]
    right_uris = cluster_uris[right]
    nonempty_uri_groups = {frozenset(uri_set) for uri_set in (left_uris, right_uris) if uri_set}
    if len(nonempty_uri_groups) > 1 and not (left_uris & right_uris):
        return False
    left_key = cluster_keys[left]
    right_key = cluster_keys[right]
    if left_key and right_key and left_key != right_key:
        return False
    return True


def resolve_entities(
    entities,
    data_facts,
    object_facts,
    source,
    schema,
    verifier=None,
    fuzzy_threshold=0.92,
    max_candidates=32,
):
    """Return conservative merge clusters plus auditable unresolved candidates."""
    uri_map = source_uri_map(source)
    entities = deepcopy(entities)
    by_id = {entity["id"]: entity for entity in entities}
    pair_ids = _candidate_pairs(
        entities, uri_map, data_facts, schema, fuzzy_threshold, max_candidates
    )
    candidates = []
    accepted = []
    for left_id, right_id in pair_ids:
        left, right = by_id[left_id], by_id[right_id]
        if left["class_id"] != right["class_id"]:
            continue
        features = _pair_features(
            left, right, data_facts, object_facts, uri_map, schema
        )
        decision, reason = _decide(features, verifier)
        row = {
            "left_id": left_id,
            "right_id": right_id,
            "class_id": left["class_id"],
            "left_label": left.get("label"),
            "right_label": right.get("label"),
            "decision": decision,
            "reason": reason,
            "features": features,
        }
        candidates.append(row)
        if decision == "same":
            accepted.append(row)

    parent = {entity["id"]: entity["id"] for entity in entities}
    cluster_uris = {
        entity["id"]: _entity_uris(entity, uri_map) for entity in entities
    }
    cluster_keys = {
        entity["id"]: _entity_keys(entity, data_facts, schema)[1]
        for entity in entities
    }

    def find(value):
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    rejected_unions = []
    for row in accepted:
        left = find(row["left_id"])
        right = find(row["right_id"])
        if left == right:
            continue
        if not _can_union(left, right, cluster_uris, cluster_keys):
            rejected_unions.append(
                {
                    "left_id": left,
                    "right_id": right,
                    "reason": "transitive merge would create identifier conflict",
                }
            )
            continue
        if right < left:
            left, right = right, left
        parent[right] = left
        cluster_uris[left] |= cluster_uris[right]
        if cluster_keys[left] is None:
            cluster_keys[left] = cluster_keys[right]
    clusters = defaultdict(list)
    for entity in entities:
        clusters[find(entity["id"])].append(entity["id"])
    merge_clusters = [
        sorted(members) for members in clusters.values() if len(members) > 1
    ]
    merged_ids = {value for cluster in merge_clusters for value in cluster}
    return {
        "version": "entity-resolution-v7",
        "clusters": merge_clusters,
        "candidates": candidates,
        "accepted_pairs": accepted,
        "ambiguous_candidates": [
            row for row in candidates if row["decision"] == "unknown"
        ],
        "rejected_candidates": [
            row for row in candidates if row["decision"] == "different"
        ],
        "rejected_unions": rejected_unions,
        "unresolved_entity_ids": sorted(
            entity["id"] for entity in entities if entity["id"] not in merged_ids
        ),
        "stats": {
            "entities": len(entities),
            "candidate_pairs": len(candidates),
            "auto_merged_clusters": len(merge_clusters),
            "ambiguous_pairs": sum(
                row["decision"] == "unknown" for row in candidates
            ),
            "rejected_pairs": sum(
                row["decision"] == "different" for row in candidates
            ),
        },
        "policy": {
            "automatic_merge_requires": [
                "same class and exact wiki URI",
                "same class and exact declared primary key",
            ],
            "lexical_similarity_alone_merges": False,
            "unresolved_candidates_are_retained": True,
        },
    }
