"""Revalidate the retained function catalog on each current training graph."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from . import sequential_schema_v4 as s
from .function_models_v4 import template_types
from .graph_policy_v6 import enrich
from .oak_runtime_v6 import run_function
from .program_contract_v6 import validate_program


def _target_class(parameter):
    return parameter.get("class_id") or (parameter.get("resolver") or {}).get(
        "class_id"
    )


def _entity_matches(entity, target, schema):
    return target is None or s.subclass(entity["class_id"], target, schema)


def _normalized_label(value):
    return " ".join(str(value or "").casefold().split())


def _test_arguments(record):
    if record.get("arguments") is not None:
        return deepcopy(record["arguments"])
    extraction = record.get("parameter_extraction") or {}
    if extraction.get("arguments") is not None:
        return deepcopy(extraction["arguments"])
    return None


def _candidate_templates(function_id, tests, probes):
    records = []
    for source, values in (("current_tests", tests or []), ("history", probes or [])):
        for record in values:
            if record.get("function_id") != function_id:
                continue
            arguments = _test_arguments(record)
            if arguments is None:
                continue
            if record.get("status") not in (None, "passed"):
                continue
            records.append(
                {
                    "source": source,
                    "record": record,
                    "arguments": arguments,
                    "fixture_graph": record.get("graph"),
                }
            )
    return records


def _template_index(tests, probes):
    index = {}
    for source, values in (("current_tests", tests or []), ("history", probes or [])):
        for record in values:
            arguments = _test_arguments(record)
            if arguments is None:
                continue
            if record.get("status") not in (None, "passed"):
                continue
            function_id = record.get("function_id")
            if not function_id:
                continue
            index.setdefault(function_id, []).append(
                {
                    "source": source,
                    "record": record,
                    "arguments": arguments,
                    "fixture_graph": record.get("graph"),
                }
            )
    return index


def _rebind_entity(parameter, value, template_graph, schema, graph, receipts):
    target = _target_class(parameter)
    entities = [entity for entity in graph.get("entities", []) if _entity_matches(entity, target, schema)]
    if value in {entity["id"] for entity in entities}:
        return value
    original = next(
        (entity for entity in (template_graph or {}).get("entities", []) if entity.get("id") == value),
        None,
    )
    if original is not None and _entity_matches(original, target, schema):
        matching = [
            entity
            for entity in entities
            if entity["class_id"] == original["class_id"]
            and _normalized_label(entity.get("label")) == _normalized_label(original.get("label"))
        ]
        if matching:
            replacement = matching[0]["id"]
            receipts.append(
                {
                    "parameter": parameter["name"],
                    "old_id": value,
                    "new_id": replacement,
                    "basis": "same class and normalized label on current graph",
                }
            )
            return replacement
    if entities:
        replacement = entities[0]["id"]
        receipts.append(
            {
                "parameter": parameter["name"],
                "old_id": value,
                "new_id": replacement,
                "basis": "baseline entity of the declared current-graph class",
            }
        )
        return replacement
    raise ValueError(
        "No current-graph entity satisfies parameter "
        + parameter["name"]
        + " class "
        + str(target)
    )


def _rebind_fact(parameter, value, schema, graph, receipts):
    facts = graph.get("data_facts", [])
    entities = {entity["id"]: entity for entity in graph.get("entities", [])}
    if value in {fact["id"] for fact in facts}:
        return value
    matching = []
    for fact in facts:
        if parameter.get("property_id") and fact.get("predicate") != parameter["property_id"]:
            continue
        subject = entities.get(fact.get("subject"))
        if subject is None:
            continue
        if parameter.get("class_id") and not s.subclass(
            subject["class_id"], parameter["class_id"], schema
        ):
            continue
        matching.append(fact)
    if not matching:
        raise ValueError(
            "No current-graph fact satisfies parameter " + parameter["name"]
        )
    replacement = matching[0]["id"]
    receipts.append(
        {
            "parameter": parameter["name"],
            "old_id": value,
            "new_id": replacement,
            "basis": "matching predicate/class on current graph",
        }
    )
    return replacement


def _schema_ids(schema):
    return [item["id"] for values in schema.values() for item in values]


def _current_arguments(
    function, template, schema, graph, fixture_graph
):
    supplied = template["arguments"]
    rebound = []
    arguments = {}
    for parameter in function["parameters"]:
        name = parameter["name"]
        kind = parameter["kind"]
        value = deepcopy(supplied.get(name))
        if value is None and not parameter.get("required", True):
            arguments[name] = deepcopy(parameter.get("default"))
            continue
        if kind == "entity":
            arguments[name] = _rebind_entity(
                parameter, value, fixture_graph, schema, graph, rebound
            )
        elif kind == "entity_ids":
            values = value if isinstance(value, list) else []
            if not values:
                target = _target_class(parameter)
                candidates = [
                    entity["id"]
                    for entity in graph.get("entities", [])
                    if _entity_matches(entity, target, schema)
                ]
                if not candidates:
                    raise ValueError(
                        "No current-graph entity for entity_ids parameter " + name
                    )
                values = candidates[:1]
            arguments[name] = [
                _rebind_entity(
                    parameter, item, fixture_graph, schema, graph, rebound
                )
                for item in values
            ]
        elif kind == "fact":
            arguments[name] = _rebind_fact(parameter, value, schema, graph, rebound)
        elif kind == "schema_element":
            ids = _schema_ids(schema)
            if value in ids:
                arguments[name] = value
            else:
                preferred = [
                    candidate
                    for candidate in ids
                    if candidate
                    in {parameter.get("class_id"), parameter.get("property_id")}
                ]
                if not preferred:
                    raise ValueError(
                        "No schema element for lookup parameter " + name
                    )
                arguments[name] = preferred[0]
        elif kind == "number":
            arguments[name] = value if value is not None else 1
        elif kind == "boolean":
            arguments[name] = value if value is not None else True
        else:
            arguments[name] = value if value is not None else ""
    return arguments, rebound


def _static_check(function, schema):
    validate_program(function, schema)
    template_types(function, schema)
    elements = set(_schema_ids(schema))
    missing = sorted(set(function.get("schema_dependencies", [])) - elements)
    if missing:
        raise ValueError("Stale schema dependencies: " + repr(missing))
    for parameter in function["parameters"]:
        for field in ("class_id", "property_id"):
            if parameter.get(field) and parameter[field] not in elements:
                raise ValueError(
                    "Unknown parameter " + field + ": " + parameter[field]
                )


def _result_excerpt(result):
    value = result.get("value")
    if isinstance(value, list):
        value = value[:8]
    return {
        "kind": result.get("kind"),
        "value": value,
        "empty": result.get("empty"),
        "fact_ids": result.get("fact_ids", [])[:32],
    }


def verify_catalog_on_graph(functions, schema, graph, tests=None, history=None):
    """Return all functions plus receipts; only passed tools are exposed to the Agent."""
    if not functions:
        return {
            "version": "function-registry-v7",
            "graph_context_id": graph.get("context_id"),
            "schema_sha256": s.digest(schema),
            "graph_sha256": s.digest(graph),
            "catalog_function_ids": [],
            "available_function_ids": [],
            "unavailable_function_ids": [],
            "available_functions": [],
            "receipts": [],
            "policy": {
                "retained_history": True,
                "removed_from_catalog": False,
                "agent_scope": "passed current-graph replay only",
                "gold_or_metrics_used": False,
            },
        }
    receipts = []
    available = []
    enriched_markers = {"equivalence_derivations", "constraint_issues"}
    execution_graph = (
        graph
        if enriched_markers <= graph.keys()
        else enrich(schema, graph)
    )
    template_index = _template_index(tests, history)
    if history is None:
        template_index = _template_index(tests, tests)
    for function in sorted(functions, key=lambda value: value["id"]):
        receipt = {
            "function_id": function["id"],
            "definition_sha256": s.digest(function),
            "graph_context_id": graph.get("context_id"),
            "schema_sha256": s.digest(schema),
            "graph_sha256": s.digest(graph),
            "status": "failed",
            "acceptance_basis": "current_graph_execution_only",
            "uses_gold": False,
            "uses_em_f1": False,
        }
        try:
            _static_check(function, schema)
            templates = template_index.get(function["id"], [])
            if not templates:
                raise ValueError(
                    "No bound execution fixture exists for registry replay"
                )
            template = templates[0]
            arguments, rebound = _current_arguments(
                function,
                template,
                schema,
                graph,
                template.get("fixture_graph"),
            )
            result = run_function(
                function, arguments, schema, execution_graph, already_enriched=True
            )
            expectation = template["record"].get("expectation", "executes")
            if expectation == "nonempty" and result.get("empty"):
                raise ValueError("Replay returned an empty result")
            receipt.update(
                {
                    "status": "passed",
                    "template_source": template["source"],
                    "arguments": arguments,
                    "fixture_rebindings": rebound,
                    "result": _result_excerpt(result),
                    "observation": (
                        "Executable on the current graph; this is not an "
                        "assertion that the observed value answers any question."
                    ),
                }
            )
            available.append(function)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            ArithmeticError,
            InvalidOperation,
            SyntaxError,
        ) as exc:
            receipt["error"] = str(exc)[:2000]
            receipt["error_code"] = getattr(exc, "code", "REGISTRY_REPLAY_FAILED")
        receipts.append(receipt)
    return {
        "version": "function-registry-v7",
        "graph_context_id": graph.get("context_id"),
        "schema_sha256": s.digest(schema),
        "graph_sha256": s.digest(graph),
        "catalog_function_ids": [function["id"] for function in functions],
        "available_function_ids": [function["id"] for function in available],
        "unavailable_function_ids": [
            function["id"]
            for function in functions
            if function["id"]
            not in {available_function["id"] for available_function in available}
        ],
        "available_functions": deepcopy(available),
        "receipts": receipts,
        "policy": {
            "retained_history": True,
            "removed_from_catalog": False,
            "agent_scope": "passed current-graph replay only",
            "gold_or_metrics_used": False,
        },
    }


def latest_successful_receipts(history):
    latest = {}
    for entry in history:
        for receipt in entry.get("receipts", []):
            if receipt.get("status") != "passed":
                continue
            key = receipt["function_id"]
            latest[key] = deepcopy(receipt)
    return latest
