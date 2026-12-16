"""Executable, source-aware structural probes for predicate paths declared by v6 requirements."""

from collections import defaultdict

from .domain_graph_v6 import evidence_witnesses
from .sequential_schema_v4 import source_material


def reverse_questions(schema):
    """Generate *structural* questions, retaining executable property IDs and direction."""
    classes = {c["id"]: c["label"] for c in schema["classes"]}
    probes = {}
    for kind in ("object_properties", "data_properties"):
        for p in schema[kind]:
            tail = p["range"] if kind == "object_properties" else p["datatype"]
            probes[p["id"]] = {
                "from": p["domain"],
                "to": tail,
                "property": p["id"],
                "question": f"Given a {classes[p['domain']]}, what is its {p['label']}?",
                "kind": kind,
            }
    return probes


def select_connected(choices, anchors):
    """Require one fact per predicate, joined by entity IDs. Equal literals alone never join rows."""

    def nodes(f):
        return {f["subject"], f["object"]} if "object" in f else {f["subject"]}

    def extend(remaining, seen, chosen):
        if not remaining:
            return chosen
        for predicate in sorted(remaining):
            for f in choices[predicate]:
                ends = nodes(f)
                if ends & seen:
                    answer = extend(remaining - {predicate}, seen | ends, chosen + [f["id"]])
                    if answer:
                        return answer
        return None

    for p in sorted(choices):
        for fact in choices[p]:
            if anchors is None or fact["id"] in anchors:
                answer = extend(set(choices) - {p}, nodes(fact), [fact["id"]])
                if answer:
                    return answer
    return None


def check_paths(source, schema, graph, requirements, checks):
    """Review obligations, never promote the result to a verified natural-language answer."""
    material = source_material(source)
    probes = reverse_questions(schema)
    indexed = {c["requirement_id"]: c for c in checks}
    needs = {n["id"]: n for n in requirements["needs"]}
    if len(indexed) != len(checks) or set(indexed) != set(needs):
        raise ValueError("Inconsistent requirement coverage")
    witnesses = {w["requirement_id"]: w for w in evidence_witnesses(requirements, checks, graph)}
    table = source["table"]
    columns = {c["id"]: c["column"] for c in table["cells"] if c["row"] not in table["header_rows"]}
    headers = {c["id"]: c["column"] for c in table["cells"] if c["row"] in table["header_rows"]}
    facts = defaultdict(list)
    for fact in graph["object_facts"] + graph["data_facts"]:
        if not fact["id"].startswith("Axiom_"):
            facts[fact["predicate"]].append(fact)
    outcomes = []
    for rid, old in witnesses.items():
        check = indexed[rid]
        if check["status"] != "covered" or check["realization"] != "predicate_path":
            continue
        pids = sorted(set(check["schema_ids"]) & probes.keys())
        choices = {p: facts[p] for p in pids}
        missing = [p for p in pids if not facts[p]]
        exact, via_column = set(), set()
        for ref in needs[rid]["evidence"]:
            address = ref["source_id"]
            quote = ref["quote"].strip()
            if not quote or quote not in material.get(address, ""):
                raise ValueError("Unverified need evidence")
            for options in choices.values():
                for f in options:
                    for ev in f["evidence"]:
                        sid = ev["source_id"]
                        literal = ev["quote"]
                        if not literal.strip() or literal not in material.get(sid, ""):
                            continue
                        if sid == address and quote in literal:
                            exact.add(f["id"])
                        if address in headers and headers[address] == columns.get(sid):
                            via_column.add(f["id"])
        witness = None
        if not pids:
            state = "no_predicate"
        elif missing:
            state = "missing_predicate"
        else:
            for candidate, state in [
                (exact, "exact_anchor"),
                (via_column, "header_anchor"),
                (None, "unanchored"),
            ]:
                witness = select_connected(choices, candidate)
                if witness:
                    break
            else:
                state = "disconnected"
        outcomes.append(
            {
                "requirement": rid,
                "old": old["status"],
                "state": state,
                "missing": missing,
                "witness": witness,
                "predicates": pids,
                "anchor_facts": sorted((exact | via_column) & set(witness or [])),
            }
        )
    return outcomes
