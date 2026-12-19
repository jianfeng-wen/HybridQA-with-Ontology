"""Compile typed literal paths into a shared-variable conjunctive query."""

from .joint_schema_v6 import walk


def compile_query(schema, route):
    """Identical prefixes share variables. Distinct paths never join on equal literal text."""
    if route.get("gaps") or not route["output"]:
        raise ValueError("Resolve route gaps before executable compilation")
    patterns = []
    prefixes = {(): "v0"}
    endpoints = []
    for path in route["selectors"] + [route["output"]]:
        walk(schema, route["root"], path)
        for i, step in enumerate(path):
            prefix = tuple(path[: i + 1])
            if prefix in prefixes:
                continue
            current = prefixes[tuple(path[:i])]
            target = f"v{len(prefixes)}"
            prefixes[prefix] = target
            reverse = step.startswith("^")
            patterns.append(
                {
                    "subject": target if reverse else current,
                    "predicate": step.removeprefix("^"),
                    "object": current if reverse else target,
                    "literal": i == len(path) - 1,
                }
            )
        endpoints.append(prefixes[tuple(path)])
    return {
        "root_class": route["root"],
        "patterns": patterns,
        "selectors": endpoints[:-1],
        "output": endpoints[-1],
        "semantics": "identical_path_prefix_shares_variable",
    }


def execute(plan, graph, values, *, max_bindings=10000):
    """Exact typed comparisons over explicit facts. Exhausting the budget is an error."""
    if len(values) != len(plan["selectors"]) or max_bindings < 1:
        raise ValueError("Supply exactly one value per selector and a positive budget")
    facts = {}
    for kind in ("object_facts", "data_facts"):
        for fact in graph[kind]:
            literal = kind == "data_facts"
            value = fact["value"] if literal else fact["object"]
            facts.setdefault((fact["predicate"], literal), []).append((fact["subject"], value, fact["id"]))
    rows = [({"v0": e["id"]}, []) for e in graph["entities"] if e["class_id"] == plan["root_class"]]
    if len(rows) > max_bindings:
        raise ValueError("Query binding budget exceeded")
    expected = {}
    for var, val in zip(plan["selectors"], values, strict=True):
        if var in expected and (type(expected[var]) is not type(val) or expected[var] != val):
            return []
        expected[var] = val

    def equal(a, b):
        return type(a) is type(b) and a == b

    for pattern in plan["patterns"]:
        candidates = []
        for row, trace in rows:
            for subject, obj, fid in facts.get((pattern["predicate"], pattern["literal"]), []):
                bindings = ((pattern["subject"], subject), (pattern["object"], obj))
                if any(var in row and not equal(row[var], value) for var, value in bindings):
                    continue
                new = dict(row)
                for var, value in bindings:
                    if var in new and not equal(new[var], value):
                        break
                    new[var] = value
                else:
                    if any(var in new and not equal(new[var], val) for var, val in expected.items()):
                        continue
                    candidates.append((new, trace + [fid]))
                    if len(candidates) > max_bindings:
                        raise ValueError("Query binding budget exceeded")
        rows = candidates
    return [{"value": row[plan["output"]], "fact_ids": list(dict.fromkeys(trace))} for row, trace in rows]
