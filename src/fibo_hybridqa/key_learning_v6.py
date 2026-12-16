"""Discover source-local key candidates and test them without changing adopted snapshots."""

from collections import Counter, defaultdict
from copy import deepcopy
from itertools import combinations
from unicodedata import normalize

from .graph_bindings_v4 import path_values
from .graph_identity_v6 import canonicalize_fact_ids
from .sequential_schema_v4 import digest


def minimal_sets(differences, max_size=3):
    """A key must hit every set of fields separating a pair of records."""
    from pysat.examples.hitman import Hitman

    conflicts = set(map(frozenset, differences))
    if not conflicts or frozenset() in conflicts:
        return []
    # Removing supersets leaves the feasible solutions unchanged.
    reduced = [sorted(s) for s in conflicts if not any(other < s for other in conflicts)]
    result = []
    with Hitman(bootstrap_with=sorted(reduced), htype="sorted") as solver:
        for key in solver.enumerate():
            if len(key) > max_size:
                break
            result.append(sorted(key))
    return sorted(result, key=lambda x: (len(x), x))


def signature(row, fields):
    """Absent and multivalued key components are unbound, never an equality match."""
    values = tuple(row.get(k) for k in fields)
    return values if fields and all(x is not None and x != "" for x in values) else None


def metrics(groups, key):
    total = missing = duplicates = pairs = 0
    problem_contexts = []
    for context, records in groups.items():
        counts = Counter(signature(r, key) for r in records)
        absent = counts.pop(None, 0)
        extra = sum(n - 1 for n in counts.values())
        if absent or extra:
            problem_contexts.append(context)
        total += len(records)
        missing += absent
        duplicates += extra
        pairs += sum(n * (n - 1) // 2 for n in counts.values())
    return {
        "total": total,
        "unbound": missing,
        "duplicate_nodes": duplicates,
        "collision_pairs": pairs,
        "problem_contexts": problem_contexts,
    }


def discover(groups, fields, base=(), max_size=3):
    """Find minimal keys, or minimal additions to an existing key, inside each graph."""
    rows = [r for batch in groups.values() for r in batch]
    if not rows:
        return []
    complete = {f for f in fields if all(signature(r, [f]) for r in rows)}
    if set(base) - complete:
        return []
    differences = set()
    for batch in groups.values():
        for a, b in combinations(batch, 2):
            if base and signature(a, base) != signature(b, base):
                continue
            diff = frozenset(k for k in complete if a[k] != b[k])
            if not diff:
                return []
            differences.add(diff)
    return [list(base) + added for added in minimal_sets(differences, max_size - len(base))]


def class_records(schema, graphs):
    """Keep IDs only as the values of actual object relations, never as candidate self-keys."""
    classes = {c["id"]: c for c in schema["classes"]}
    result = {cid: {} for cid in classes}
    for context, graph in graphs.items():
        by_node = defaultdict(lambda: defaultdict(set))
        for f in graph["data_facts"] + graph["object_facts"]:
            if not f["id"].startswith("Axiom_"):
                by_node[f["subject"]][f["predicate"]].add(f.get("object", f.get("value")))
        for e in graph["entities"]:
            cid = e["class_id"]
            row = {k: next(iter(values)) for k, values in by_node[e["id"]].items() if len(values) == 1}
            for path in classes[cid]["primary_key"]:
                if len(path) > 1:
                    values = path_values(graph, e["id"], path)
                    if len(values) == 1:
                        row["/".join(path)] = next(iter(values))
            result[cid].setdefault(context, []).append(row)
    return result


def revision_history(groups, fields):
    """Check the last prefix's hypotheses on each new batch before refitting."""
    seen, active, history = {}, [], []
    for context in sorted(groups):
        batch = {context: groups[context]}
        failed = []
        for key in active:
            score = metrics(batch, key)
            if score["unbound"] or score["collision_pairs"]:
                failed.append({"key": key, "stats": score})
        seen.update(batch)
        new = discover(seen, fields)
        if active != new:
            history.append(
                {
                    "context": context,
                    "rejected": failed,
                    "minimal": new,
                    "superseded": [
                        k for k in active if k not in new and not any(r["key"] == k for r in failed)
                    ],
                }
            )
        active = new
    return history


def profile(schema, graphs):
    groups = class_records(schema, graphs)
    result = {}
    for c in schema["classes"]:
        cid = c["id"]
        batches = groups[cid]
        current = ["/".join(p) for p in c["primary_key"]]
        fields = {
            p["id"]: p
            for k in ("object_properties", "data_properties")
            for p in schema[k]
            if p["domain"] == cid
        }
        safe = {k for k, p in fields.items() if p.get("numeric_role") not in ("quantity", "scalar")}
        safe.update(current)
        stats = metrics(batches, current)
        info = {
            "current": current,
            "contexts": len(batches),
            "baseline": stats,
            "all_minimal": discover(batches, set(fields) | set(current)),
            "non_measure_minimal": discover(batches, safe),
            "revisions": revision_history(batches, safe),
        }
        # Candidates based on collisions alone are provisional. Check missing values on ALL rows.
        if stats["duplicate_nodes"]:
            collisions = set()
            for records in batches.values():
                for a, b in combinations(records, 2):
                    key = signature(a, current)
                    if key and key == signature(b, current):
                        collisions.add(
                            frozenset(
                                f
                                for f in fields
                                if signature(a, [f]) and signature(b, [f]) and a[f] != b[f]
                            )
                        )
            options = []
            for add in minimal_sets(collisions):
                candidate = current + add
                score = metrics(batches, candidate)
                flags = []
                if set(add) - safe:
                    flags.append("measure")
                if score["unbound"] > stats["unbound"]:
                    flags.append("coverage_loss")
                if score["duplicate_nodes"]:
                    flags.append("collisions")
                options.append({"key": candidate, "stats": score, "flags": flags})
            info["refinements"] = options
        result[cid] = info
    return result


def norm(text):
    return " ".join(normalize("NFKC", text).casefold().split())


def evidence_scores(records, key):
    """A linked page is a noisy reference label, not an input feature."""
    grouped, by_page, by_value = defaultdict(list), defaultdict(set), defaultdict(set)
    missing = unlinked = collisions = splits = 0
    examples = []
    if set(key).intersection({"wiki", "context", "id", "body"}):
        raise ValueError("Identity leakage")
    for r in records:
        sig = signature(r["fields"], key)
        if not sig:
            missing += 1
        if not r["wiki"]:
            unlinked += 1
        if not sig or not r["wiki"]:
            continue
        grouped[r["context"]].append((sig, r))
        by_page[r["wiki"]].add(sig)
        by_value[sig].add(r["wiki"])
    for batch in grouped.values():
        for (ka, a), (kb, b) in combinations(batch, 2):
            if ka == kb and a["wiki"] != b["wiki"] and a["body"] != b["body"]:
                collisions += 1
                if len(examples) < 5:
                    examples.append([a["id"], b["id"]])
            if ka != kb and a["wiki"] == b["wiki"]:
                splits += 1
    return {
        "total": len(records),
        "unbound": missing,
        "unlinked": unlinked,
        "scored": sum(map(len, grouped.values())),
        "local_collision_pairs": collisions,
        "local_split_pairs": splits,
        "distinct_pages": len(by_page),
        "pages_with_multiple_keys": sum(len(v) > 1 for v in by_page.values()),
        "keys_with_multiple_pages": sum(len(v) > 1 for v in by_value.values()),
        "examples": examples,
    }


def learn_mentions(records, fields):
    """Infer discriminators from different linked objects without splitting confirmed repeats."""
    if set(fields).intersection({"wiki", "context", "id", "body"}):
        raise ValueError("Identity leakage")
    grouped = defaultdict(list)
    for r in records:
        if r["wiki"]:
            grouped[r["context"]].append(r)
    distinct, forbidden = [], set()
    for batch in grouped.values():
        for a, b in combinations(batch, 2):
            diff = {
                k
                for k in fields
                if signature(a["fields"], [k])
                and signature(b["fields"], [k])
                and a["fields"][k] != b["fields"][k]
            }
            if a["wiki"] == b["wiki"]:
                forbidden.update(diff)
            elif a["body"] != b["body"]:
                distinct.append(diff)
    return minimal_sets([diff - forbidden for diff in distinct])


def remap_direct(graph, cid, class_id, key):
    """Resolve direct relation keys against the existing stable target IDs, failing on collisions."""
    if not key or len(set(key)) != len(key) or any("/" in k for k in key):
        raise ValueError("Expected distinct direct components")
    out = deepcopy(graph)
    nodes = {e["id"]: e["class_id"] for e in graph["entities"]}
    moves = {}
    for e in out["entities"]:
        if e["class_id"] != class_id:
            continue
        components = []
        for field in key:
            values = path_values(graph, e["id"], [field])
            if len(values) != 1 or None in values or "" in values:
                raise ValueError("Missing or multivalued key")
            (value,) = values
            if any(f["subject"] == e["id"] and f["predicate"] == field for f in graph["object_facts"]) and (
                value not in nodes or nodes[value] == class_id
            ):
                raise ValueError("Dangling or recursive key")
            components.append([[field], value])
        old = e["id"]
        e["id"] = "E_" + digest([cid, class_id, components])[:24]
        moves[old] = e["id"]
    if len({e["id"] for e in out["entities"]}) != len(out["entities"]):
        raise ValueError("Refuse to collapse distinct records")
    for group in ("object_facts", "data_facts"):
        for f in out[group]:
            if f["id"].startswith("Axiom_"):
                raise ValueError("Use asserted facts first")
            for k in ("subject", "object"):
                if k in f:
                    f[k] = moves.get(f[k], f[k])
    fact_map = canonicalize_fact_ids(out, cid)
    if len(fact_map) != len(graph["object_facts"]) + len(graph["data_facts"]):
        raise ValueError("Non-unique fact IDs")
    if len(set(fact_map.values())) != len(fact_map):
        raise ValueError("Collapsed assertions")
    return out, {
        "entities": moves,
        "facts": {a: b for a, b in fact_map.items() if a != b},
    }


def date_value(value):
    """Accept complete, unambiguous dates only. A season or year span must not enter this scope."""
    import re
    from datetime import date

    from dateutil.parser import parse, parserinfo

    if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return date.fromisoformat(value).isoformat()
    if not re.fullmatch(r"(?:\d{1,2} [A-Za-z]+|[A-Za-z]+ \d{1,2}\s*,?) \d{4}", value):
        raise ValueError("Not a complete event date")
    (month,) = re.findall(r"[A-Za-z]+", value)
    if parserinfo().month(month) is None:
        raise ValueError("Expected an English month")
    return parse(value, fuzzy=False).date().isoformat()


def confirmed_aliases(cells, paragraphs, graph, predicate):
    """Accept a surface name only if every mention points back to the same unambiguous page."""
    from .evidence_fusion_v6 import linked

    pages = {p["wiki_id"]: p for p in paragraphs if p["kind"] == "linked_passage"}
    targets = defaultdict(set)
    for cell in cells:
        page = linked(cell, pages)
        targets[norm(cell["raw_text"])].add(page["id"] if page else None)
    names, subjects = defaultdict(set), defaultdict(set)
    for fact in graph["data_facts"]:
        if fact["predicate"] != predicate:
            continue
        subjects[norm(fact["value"])].add(fact["subject"])
        for ref in fact["evidence"]:
            if ref["quote"] == fact["value"]:
                names[ref["source_id"]].add(fact["value"])
    result = {}
    for page in pages.values():
        variant = names[page["id"]]
        if len(variant) != 1:
            continue
        (name,) = variant
        if name not in page["text"] or len(subjects[norm(name)]) != 1:
            continue
        for alias, ids in targets.items():
            if ids == {page["id"]} and (not subjects[alias] or subjects[alias] == subjects[norm(name)]):
                result[alias] = {"name": name, "passage": page["id"]}
    return result
