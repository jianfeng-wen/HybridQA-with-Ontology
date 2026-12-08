"""Typed JSON schema, primary-key graph merge, and bounded operator pipelines."""
import copy
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import math
from difflib import SequenceMatcher
from .expressions import evaluate as evaluate_expression, fields as expression_fields


TYPES = {"string": str, "number": (int, float), "boolean": bool, "array": list}


def check_value(value, kind):
    return (kind in TYPES and isinstance(value, TYPES[kind])
            and (kind != "number" or (not isinstance(value, bool) and math.isfinite(value))))


def validate_schema(schema):
    entities = schema["entities"]
    if not entities:
        raise ValueError("Schema needs entity types")
    for name, spec in entities.items():
        props = spec["properties"]
        if spec["primary_key"] not in props:
            raise ValueError(f"{name}: missing primary key property")
        if any(kind not in TYPES for kind in props.values()):
            raise ValueError(f"{name}: unsupported property type")
        if props[spec["primary_key"]] not in ("string", "number"):
            raise ValueError("Primary keys must be scalar")
    for name, rel in schema["relations"].items():
        if not {"source", "target"} <= set(rel):
            raise ValueError(f"Relation {name} requires keys source and target (not subject/object)")
        if set(rel) - {"source", "target", "characteristics", "inverse_of", "description"}:
            raise ValueError(f"Relation {name} has unsupported keys; put cardinality in axioms.restrictions")
        if rel["source"] not in entities or rel["target"] not in entities:
            raise ValueError(f"{name}: unknown endpoint type")


def entity_id(kind, key):
    raw = json.dumps([kind, key], ensure_ascii=False, sort_keys=True)
    return kind + ":" + hashlib.sha256(raw.encode()).hexdigest()[:16]


def build_graph(schema, candidates):
    """Merge chunk extractions; reject conflicts instead of silently overwriting facts."""
    validate_schema(schema)
    nodes, edges = {}, {}
    for chunk_index, candidate in enumerate(candidates):
        for item in candidate["entities"]:
            kind, props = item["type"], item["properties"]
            if kind not in schema["entities"]:
                raise ValueError(f"Unknown entity type: {kind}")
            spec = schema["entities"][kind]
            key = props[spec["primary_key"]]
            if key is None or key == "":
                raise ValueError("Empty primary key")
            for field, value in props.items():
                if field not in spec["properties"] or not check_value(value, spec["properties"][field]):
                    raise ValueError(f"Invalid property {kind}.{field}: {value!r}")
            eid = entity_id(kind, key)
            node = nodes.setdefault(eid, {"id": eid, "type": kind, "properties": {}, "sources": []})
            for field, value in props.items():
                if field in node["properties"] and node["properties"][field] != value:
                    raise ValueError(f"Conflicting values for {kind}/{key}/{field}")
                node["properties"][field] = value
            if chunk_index not in node["sources"]:
                node["sources"].append(chunk_index)
        for item in candidate["relations"]:
            kind = item["type"]
            if kind not in schema["relations"]:
                raise ValueError(f"Unknown relation: {kind}")
            spec = schema["relations"][kind]
            src = entity_id(spec["source"], item["source_key"])
            dst = entity_id(spec["target"], item["target_key"])
            key = (kind, src, dst)
            edge = edges.setdefault(key, {"type": kind, "source": src, "target": dst, "sources": []})
            edge["sources"].append(chunk_index)
    for edge in edges.values():
        if edge["source"] not in nodes or edge["target"] not in nodes:
            raise ValueError(f"Dangling relation: {edge}")
    return {"entities": list(nodes.values()), "relations": list(edges.values())}


def resolve(value, args):
    if isinstance(value, str) and value.startswith("$"):
        return args[value[1:]]
    if isinstance(value, dict):
        return {k: resolve(v, args) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, args) for v in value]
    return value


def lookup_entities(graph, entity_type, property_filters=None, entity_ids=None, primary_key=None,
                    name_query=None, text_query=None, fuzzy=True, top_k=None, min_score=0.0):
    rows = [n for n in graph["entities"] if n["type"] == entity_type and
            (entity_ids is None or n["id"] in entity_ids) and
            all(n["properties"].get(k) == v for k, v in {**(primary_key or {}), **(property_filters or {})}.items())]
    query = name_query if name_query is not None else text_query
    if query is not None:
        query = str(query).casefold()
        scored = []
        for row in rows:
            text = (str(row["properties"].get("name", "")) if name_query is not None else
                    " ".join(str(v) for v in row["properties"].values())).casefold()
            score = 1.0 if query in text else SequenceMatcher(None, query, text).ratio() if fuzzy else 0.0
            if score > 0 and score >= min_score:
                scored.append((score, row))
        rows = [row for _, row in sorted(scored, key=lambda pair: (-pair[0], pair[1]["id"]))]
    if top_k is not None:
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        rows = rows[:top_k]
    return rows


def traverse_relations(graph, rows, relation, direction="outgoing", max_hops=1):
    if direction not in ("outgoing", "incoming") or not 1 <= max_hops <= 8:
        raise ValueError("Traversal requires a direction and 1..8 hops")
    src, dst = ("source", "target") if direction == "outgoing" else ("target", "source")
    frontier = {n["id"] for n in rows}
    seen, visited, evidence = set(frontier), set(), []
    for _ in range(max_hops):
        reached = set()
        for edge in graph["relations"]:
            if edge["type"] == relation and edge[src] in frontier:
                reached.add(edge[dst])
                evidence.append(copy.deepcopy(edge))
        visited |= reached
        frontier = reached - seen
        seen |= reached
    return [n for n in graph["entities"] if n["id"] in visited], evidence


def filter_categorical(rows, field, values, exclude=False):
    return [n for n in rows if (n.get("properties", n).get(field) in values) != exclude]


def filter_numeric(rows, field, maximum=None, minimum=None, equals=None, not_equals=None,
                   minimum_exclusive=False, maximum_exclusive=False):
    result = []
    for row in rows:
        value = row.get("properties", row).get(field)
        if (check_value(value, "number") and (equals is None or value == equals)
            and (not_equals is None or value != not_equals)
            and (maximum is None or value <= maximum) and (minimum is None or value >= minimum)
            and (not maximum_exclusive or maximum is None or value < maximum)
            and (not minimum_exclusive or minimum is None or value > minimum)):
            result.append(row)
    return result


def filter_set_overlap(rows, field, values, mode="all", minimum_overlap=1):
    if mode not in ("all", "any", "minimum"):
        raise ValueError("Overlap mode must be all/any/minimum")
    requested = set(values)
    return [n for n in rows if field in n.get("properties", n) and
            (requested <= set(n.get("properties", n)[field]) if mode == "all" else
             len(requested & set(n.get("properties", n)[field])) >= (minimum_overlap if mode == "minimum" else 1))]


def filter_relation_connected(graph, rows, relation, anchor_ids):
    connected = {e["source"] for e in graph["relations"]
                 if e["type"] == relation and e["target"] in anchor_ids}
    return [n for n in rows if n["id"] in connected]


def project_properties(rows, fields):
    return [{**{key: n[key] for key in ("id", "type") if key in n},
             **{field: n.get("properties", n).get(field) for field in fields}} for n in rows]


def aggregate_values(rows, operation, field=None, group_by=None):
    if group_by is not None:
        groups = {}
        for row in rows:
            props = row.get("properties", row)
            key = props[group_by]
            groups.setdefault(key, []).append(row)
        return [{group_by: key, operation: aggregate_values(group, operation, field)}
                for key, group in sorted(groups.items(), key=lambda pair: str(pair[0]))]
    if operation == "count":
        return len(rows)
    values = (list(rows) if field is None and all(check_value(row, "number") for row in rows) else
              [n.get("properties", n).get(field) for n in rows])
    if any(not check_value(v, "number") for v in values):
        raise ValueError("Aggregation requires numeric properties; return a scalar string/date with calculate(expression={field:...}) after selecting one row")
    if operation == "sum":
        return sum(values)
    if operation not in ("min", "max", "average"):
        raise ValueError("Unknown aggregation")
    if not values:
        return None
    return {"min": min, "max": max, "average": lambda vs: sum(vs) / len(vs)}[operation](values)


def calculate_values(rows, expression, decimal_places=None, suffix="", labels=None, as_string=False):
    """Bounded arithmetic adaptation; no Python code/eval is accepted."""
    if decimal_places is not None and (type(decimal_places) is not int or not 0 <= decimal_places <= 10):
        raise ValueError("decimal_places must be 0..10")
    values = []
    for row in rows:
        value = evaluate_expression(expression, row.get("properties", row))
        if value is None:
            values.append(None)
            continue
        if labels is not None:
            if (not isinstance(labels, dict) or set(labels) != {"positive", "negative", "zero"}
                    or any(not isinstance(label, str) for label in labels.values())):
                raise ValueError("Classification labels require positive,negative,zero")
            values.append(labels["positive" if value > 0 else "negative" if value < 0 else "zero"])
            continue
        if value is None or isinstance(value, (str, bool)):
            values.append(value)
            continue
        value = Decimal(str(value))
        if decimal_places is not None:
            value = value.quantize(Decimal(1).scaleb(-decimal_places), rounding=ROUND_HALF_UP)
        values.append((format(value, "f") + suffix) if suffix or as_string else float(value))
    return values[0] if len(values) == 1 else values


def support_ids(rows):
    if not isinstance(rows, list):
        return set()
    return {eid for row in rows if isinstance(row, dict)
            for eid in row.get("_support_ids", [row["id"]] if "id" in row else [])}


def where_rows(rows, predicate):
    result = []
    for row in rows:
        value = evaluate_expression(predicate, row.get("properties", row))
        if type(value) is not bool:
            raise ValueError("where predicate must evaluate to boolean")
        if value:
            result.append(row)
    return result


def derive_rows(rows, field, expression, value_type="number"):
    result = []
    for row in rows:
        props = row.get("properties", row)
        if field in props:
            raise ValueError("Derived fields must not overwrite source properties")
        value = evaluate_expression(expression, props)
        if isinstance(value, Decimal):
            value = float(value)
        if value is not None and not check_value(value, value_type):
            raise ValueError(f"Derived {field} does not match declared {value_type}")
        result.append({**row, "properties": {**props, field: value}})
    return result


def window_rows(rows, order_by, field, output_field, lag=1):
    if type(lag) is not int or lag < 1 or lag > 365:
        raise ValueError("window lag must be 1..365")
    ordered = sorted(rows, key=lambda row: row.get("properties", row)[order_by])
    result = []
    for index, row in enumerate(ordered):
        props = row.get("properties", row)
        if output_field in props:
            raise ValueError("Window output must not overwrite source properties")
        previous = ordered[index-lag] if index >= lag else None
        result.append({**row, "properties": {**props, output_field: previous.get("properties", previous)[field] if previous else None},
                       "_support_ids": sorted(support_ids([row]) | support_ids([previous] if previous else []))})
    return result


def rank_rows(rows, field, descending=True, top_k=1, tie_breaker=None):
    if type(top_k) is not int or top_k < 1:
        raise ValueError("rank top_k must be positive")
    rows = [row for row in rows if row.get("properties", row).get(field) is not None]
    if tie_breaker:
        rows = sorted(rows, key=lambda row: row.get("properties", row)[tie_breaker])
    return sorted(rows, key=lambda row: row.get("properties", row)[field], reverse=descending)[:top_k]


def reduce_rows(rows, summaries):
    values = {}
    for name, spec in summaries.items():
        operation, field = spec["operation"], spec.get("field")
        selected = [row for row in rows if field is None or row.get("properties", row).get(field) is not None]
        if operation in ("first", "last"):
            if not selected:
                value = None
            else:
                ordered = sorted(selected, key=lambda row: row.get("properties", row)[spec["order_by"]])
                value = ordered[0 if operation == "first" else -1].get("properties", ordered[0 if operation == "first" else -1])[field]
        else:
            value = aggregate_values(selected, operation, field)
        values[name] = value
    return [{"properties": values, "_support_ids": sorted(support_ids(rows))}]


def format_value(value, decimal_places=None, suffix="", as_string=True):
    if isinstance(value, list):
        if len(value) != 1:
            raise ValueError("Scalar formatting needs one value")
        value = value[0]
    if isinstance(value, (dict, type(None))):
        raise ValueError("format requires a scalar")
    if isinstance(value, (str, bool)):
        return str(value) + suffix
    if decimal_places is not None and (type(decimal_places) is not int or not 0 <= decimal_places <= 10):
        raise ValueError("decimal_places must be 0..10")
    decimal = Decimal(str(value))
    if decimal_places is not None:
        decimal = decimal.quantize(Decimal(1).scaleb(-decimal_places), rounding=ROUND_HALF_UP)
    return format(decimal, "f") + suffix if as_string or suffix else float(decimal)


OPS = {"lookup", "traverse", "categorical", "numeric", "overlap", "connected", "project", "aggregate", "calculate", "where", "derive", "window", "rank", "reduce", "format"}
PARAMS = {
    "lookup": ({"entity_type"}, {"property_filters", "entity_ids", "primary_key", "name_query", "text_query", "fuzzy", "top_k", "min_score"}),
    "traverse": ({"relation"}, {"direction", "max_hops"}),
    "categorical": ({"field", "values"}, {"exclude"}),
    "numeric": ({"field"}, {"maximum", "minimum", "equals", "not_equals", "minimum_exclusive", "maximum_exclusive"}),
    "overlap": ({"field", "values"}, {"mode", "minimum_overlap"}),
    "connected": ({"relation", "anchor_ids"}, set()),
    "project": ({"fields"}, set()),
    "aggregate": ({"operation"}, {"field", "group_by"}),
    "calculate": ({"expression"}, {"decimal_places", "suffix", "labels", "as_string"}),
    "where": ({"predicate"}, set()),
    "derive": ({"field", "expression"}, {"value_type"}),
    "window": ({"order_by", "field", "output_field"}, {"lag"}),
    "rank": ({"field"}, {"descending", "top_k", "tie_breaker"}),
    "reduce": ({"summaries"}, set()),
    "format": (set(), {"decimal_places", "suffix", "as_string"}),
}


def input_spec(value):
    if isinstance(value, str):
        return {"type": value, "required": True}
    if not isinstance(value, dict) or "type" not in value:
        raise ValueError("Input declarations must be type names or objects with type")
    return value


def validate_kernel(kernel, bound=False):
    validate_schema(kernel["schema"])
    if not kernel["functions"]:
        raise ValueError("No functions")
    for function in kernel["functions"].values():
        if any(input_spec(kind).get("type") not in TYPES for kind in function["inputs"].values()):
            raise ValueError("Unsupported input type")
        if not function["steps"] or function["steps"][0]["op"] != "lookup":
            raise ValueError("Functions must begin with lookup")
        if any(step["op"] not in OPS for step in function["steps"]):
            raise ValueError("Undeclared operator")
        if len(function["steps"]) > 32:
            raise ValueError("Function exceeds step budget")
        # Resolve dummy inputs to detect undeclared slot references before execution.
        if not bound:
            resolve(function["steps"], {key: None for key in function["inputs"]})
        current_type, properties = None, {}
        for index, step in enumerate(function["steps"]):
            op = step["op"]
            required, optional = PARAMS[op]
            params = set(step) - {"op"}
            if not required <= params or params - required - optional:
                raise ValueError(f"Invalid parameters for {op}")
            if op == "lookup":
                current_type = step["entity_type"]
                if current_type not in kernel["schema"]["entities"]:
                    raise ValueError("Undeclared entity type")
                properties = dict(kernel["schema"]["entities"][current_type]["properties"])
            if op in ("traverse", "connected"):
                relation = kernel["schema"]["relations"].get(step["relation"])
                if relation is None:
                    raise ValueError("Undeclared relation")
                direction = step.get("direction", "outgoing")
                if direction not in ("incoming", "outgoing"):
                    raise ValueError("Invalid traversal direction")
                source, target = ("source", "target") if direction == "outgoing" else ("target", "source")
                if relation[source] != current_type:
                    raise ValueError("Relation does not accept pipeline entity type")
                if op == "traverse":
                    if step.get("max_hops", 1) != 1 and relation[source] != relation[target]:
                        raise ValueError("Multi-hop traversal requires a same-type relation")
                    current_type = relation[target]
                    properties = dict(kernel["schema"]["entities"][current_type]["properties"])
            fields = list(step.get("property_filters") or {}) if op == "lookup" else []
            fields += list(step.get("primary_key") or {})
            projected = step.get("fields", [])
            if isinstance(projected, str) and projected.startswith("$") and not bound:
                slot = projected[1:]
                if slot not in function["inputs"] or input_spec(function["inputs"][slot])["type"] != "array":
                    raise ValueError("Dynamic property list requires a declared array slot")
            elif not isinstance(projected, list):
                raise ValueError("Projection fields must be a list")
            else:
                fields += projected
            if step.get("group_by") is not None:
                fields.append(step["group_by"])
            if "field" in step and op != "derive" and not (op == "aggregate" and step["field"] is None):
                fields.append(step["field"])
            if op in ("calculate", "derive"):
                fields += expression_fields(step["expression"])
            if op == "where":
                fields += expression_fields(step["predicate"])
            if op in ("window", "rank"):
                fields += [step[key] for key in ("order_by", "tie_breaker") if step.get(key) is not None]
            if op == "reduce":
                for summary in step["summaries"].values():
                    if summary["operation"] not in ("count", "sum", "min", "max", "average", "first", "last"):
                        raise ValueError("Unsupported summary operation")
                    fields += [summary[key] for key in ("field", "order_by") if summary.get(key) is not None]
            dynamic_fields = set()
            if not bound:
                for field in fields:
                    if isinstance(field, str) and field.startswith("$"):
                        name = field[1:]
                        if name not in function["inputs"] or input_spec(function["inputs"][name])["type"] != "string":
                            raise ValueError("Dynamic property selection requires a declared string slot")
                        dynamic_fields.add(field)
            if any(field not in properties and field not in dynamic_fields for field in fields):
                raise ValueError("Undeclared property in function pipeline")
            if op == "numeric" and step["field"] not in dynamic_fields and properties[step["field"]] != "number":
                raise ValueError("Numeric filtering requires a numeric schema property")
            if op == "overlap" and step["field"] not in dynamic_fields and properties[step["field"]] != "array":
                raise ValueError("Overlap requires an array schema property")
            if op == "derive":
                if step["field"] in properties or step.get("value_type", "number") not in TYPES:
                    raise ValueError("derive needs a new field and a supported value_type")
                properties[step["field"]] = step.get("value_type", "number")
            elif op == "window":
                if step["output_field"] in properties:
                    raise ValueError("window must declare a new output_field")
                properties[step["output_field"]] = properties.get(step["field"], "number")
            elif op == "reduce":
                properties = {name: properties.get(summary.get("field"), "number") if summary["operation"] in ("first", "last") else "number"
                              for name, summary in step["summaries"].items()}
            elif op == "project" and isinstance(projected, list) and not dynamic_fields:
                properties = {field: properties[field] for field in projected}
            if op == "aggregate" and index != len(function["steps"]) - 1:
                if function["steps"][index + 1]["op"] != "format":
                    raise ValueError("Aggregation can only be followed by format")
            if op == "calculate" and index != len(function["steps"]) - 1:
                if function["steps"][index + 1]["op"] not in ("aggregate", "format"):
                    raise ValueError("Calculation can only be followed by aggregation/format")
            if op == "format" and index != len(function["steps"]) - 1:
                raise ValueError("format must terminate a pipeline")


def apply_operation(graph, rows, op, params):
    """Shared executor for kernel functions and generic/raw baselines."""
    if op not in PARAMS:
        raise ValueError("Undeclared operator")
    required, optional = PARAMS[op]
    if not required <= set(params) or set(params) - required - optional:
        raise ValueError(f"Invalid parameters for {op}")
    if op == "lookup":
        return lookup_entities(graph, **params), []
    if op == "traverse":
        return traverse_relations(graph, rows, **params)
    if op == "connected":
        return filter_relation_connected(graph, rows, **params), []
    functions = {"categorical": filter_categorical, "numeric": filter_numeric, "overlap": filter_set_overlap,
                 "project": project_properties, "calculate": calculate_values, "where": where_rows,
                 "derive": derive_rows, "window": window_rows, "rank": rank_rows, "reduce": reduce_rows}
    if op in functions:
        return functions[op](rows, **params), []
    if op == "aggregate":
        return aggregate_values(rows if isinstance(rows, list) else [rows], **params), []
    if op == "format":
        return format_value(rows, **params), []
    raise ValueError(f"Unknown operator {op}")


def execute(kernel, graph, name, args):
    if name not in kernel["functions"]:
        raise ValueError(f"Undeclared function: {name}")
    function = kernel["functions"][name]
    if set(args) - set(function["inputs"]):
        raise ValueError("Function arguments do not match declared inputs")
    args = copy.deepcopy(args)
    for field, declaration in function["inputs"].items():
        spec = input_spec(declaration)
        if field not in args:
            if spec.get("required", True):
                raise ValueError(f"Missing required argument {field}")
            args[field] = spec.get("default")
        if not (args[field] is None and spec.get("nullable", False)) and not check_value(args[field], spec["type"]):
            raise ValueError(f"Wrong type for argument {field}")
        if "enum" in spec and args[field] not in spec["enum"]:
            raise ValueError(f"Argument {field} is outside its enum")
    bound_steps = resolve(function["steps"], args)
    validate_kernel({"schema": kernel["schema"], "functions": {name: {**function, "inputs": {}, "steps": bound_steps}}}, bound=True)
    rows, trace, evidence, lineage = [], [], set(), {}
    def lineage_ids(value):
        ids = set()
        if isinstance(value, list):
            for row in value:
                if not isinstance(row, dict):
                    continue
                source = set(row.get("_support_ids", lineage.get(row.get("id"), [row["id"]] if "id" in row else [])))
                if "id" in row:
                    lineage[row["id"]] = source
                ids |= source
        return ids
    for raw in bound_steps:
        step = copy.deepcopy(raw)
        op = step.pop("op")
        # Unknown schema names must fail instead of quietly producing no evidence.
        if "entity_type" in step and step["entity_type"] not in kernel["schema"]["entities"]:
            raise ValueError("Undeclared entity type")
        if "relation" in step and step["relation"] not in kernel["schema"]["relations"]:
            raise ValueError("Undeclared relation")
        before = lineage_ids(rows) or evidence
        rows, relation_evidence = apply_operation(graph, rows, op, step)
        if op == "lookup":
            lineage.clear()
        if op == "project":
            evidence = before
        elif isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            evidence = lineage_ids(rows) if rows else (before or {node["id"] for node in graph["entities"]})
        else:
            evidence = before
        trace.append({"op": op, "parameters": step, "output": copy.deepcopy(rows),
                      "relations": relation_evidence})
    if "output_schema" in function:
        validate_json_value(rows, function["output_schema"])
    result = {"answer": rows, "evidence_ids": sorted(evidence), "trace": trace}
    if "answer_ready" in function:
        from .reasoning import annotate
        annotate(result, function["answer_ready"])
    return result


def validate_json_value(value, spec, path="output"):
    """Small explicit JSON-schema subset for executable function result contracts."""
    if not isinstance(spec, dict) or "type" not in spec:
        raise ValueError("output_schema requires a type")
    kind = spec["type"]
    if isinstance(kind, list):
        for alternative in kind:
            try:
                validate_json_value(value, {**spec, "type": alternative}, path)
                return
            except ValueError:
                pass
        raise ValueError(f"{path}: no declared output type matched")
    valid = (value is None if kind == "null" else isinstance(value, dict) if kind == "object" else
             type(value) is int if kind == "integer" else check_value(value, kind))
    if not valid:
        raise ValueError(f"{path}: expected {kind}, got {type(value).__name__}")
    if "enum" in spec and value not in spec["enum"]:
        raise ValueError(f"{path}: output not in declared enum")
    if kind == "array":
        if "items" not in spec:
            raise ValueError(f"{path}: array contract requires items")
        for index, item in enumerate(value):
            validate_json_value(item, spec["items"], f"{path}[{index}]")
    if kind == "object":
        properties = spec.get("properties", {})
        if not set(spec.get("required", [])) <= set(value):
            raise ValueError(f"{path}: missing required output properties")
        if spec.get("additionalProperties") is False and set(value) - set(properties):
            raise ValueError(f"{path}: undeclared output properties")
        for key in value.keys() & properties.keys():
            validate_json_value(value[key], properties[key], f"{path}.{key}")
