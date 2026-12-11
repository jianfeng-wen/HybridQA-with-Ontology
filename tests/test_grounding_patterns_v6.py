from copy import deepcopy

import pytest

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.grounding_patterns_v6 import (
    classify_grounding,
    summarize_grounding,
)
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.paper_function_agent_v6 import bind_arguments
from fibo_hybridqa.requirements_v2 import validate_portability


def fixture():
    evidence = [{"source_id": "cell", "quote": "Hotel"}]
    schema = {
        "classes": [
            {
                "id": "Hotel",
                "label": "Hotel",
                "description": "hotel",
                "origin": "modeling_inference",
                "evidence": evidence,
                "parents": [],
                "primary_key": [["name"]],
            }
        ],
        "object_properties": [],
        "data_properties": [
            {
                "id": "name",
                "label": "name",
                "description": "hotel name",
                "origin": "modeling_inference",
                "evidence": evidence,
                "domain": "Hotel",
                "datatype": "string",
            },
            {
                "id": "price",
                "label": "price",
                "description": "nightly price",
                "origin": "modeling_inference",
                "evidence": evidence,
                "domain": "Hotel",
                "datatype": "decimal",
                "numeric_role": "quantity",
            },
        ],
        "constraints": [],
    }
    graph = {
        "entities": [
            {
                "id": "h1",
                "class_id": "Hotel",
                "label": "Budget Inn",
                "evidence": evidence,
            },
            {
                "id": "h2",
                "class_id": "Hotel",
                "label": "Luxury Inn",
                "evidence": evidence,
            },
        ],
        "object_facts": [],
        "data_facts": [
            {
                "id": "h1_price",
                "subject": "h1",
                "predicate": "price",
                "value": "100",
                "unit": {
                    "kind": "currency",
                    "unit": "$",
                    "multiplier": "1",
                    "evidence": evidence,
                },
                "evidence": evidence,
            },
            {
                "id": "h2_price",
                "subject": "h2",
                "predicate": "price",
                "value": "300",
                "unit": {
                    "kind": "currency",
                    "unit": "$",
                    "multiplier": "1",
                    "evidence": evidence,
                },
                "evidence": evidence,
            },
        ],
    }
    return schema, graph


def records():
    return [
        {
            "id": "h1",
            "type": "Hotel",
            "primary_key": {"name": "Budget Inn"},
            "properties": {"name": "Budget Inn", "price": 100},
            "_support_ids": ["entity:h1", "h1_price"],
        },
        {
            "id": "h2",
            "type": "Hotel",
            "primary_key": {"name": "Luxury Inn"},
            "properties": {"name": "Luxury Inn", "price": 300},
            "_support_ids": ["entity:h2", "h2_price"],
        },
    ]


def specialized():
    return s.FunctionDef.model_validate(
        {
            "id": "filterHotelsByBudget",
            "label": "Filter hotels by budget",
            "description": "Return hotels at or below the supplied nightly budget.",
            "evidence": [{"source_id": "cell", "quote": "Hotel"}],
            "parameters": [
                {
                    "name": "hotels",
                    "kind": "entity_records",
                    "class_id": "Hotel",
                    "description": "observed hotel records",
                },
                {
                    "name": "budget",
                    "kind": "number",
                    "description": "nightly budget",
                },
            ],
            "steps": [
                {
                    "id": "filtered",
                    "operator": "filter_numeric",
                    "arguments": {
                        "entities": {"$param": "hotels"},
                        "conditions": [
                            {
                                "field": "price",
                                "maximum": {"$param": "budget"},
                            }
                        ],
                    },
                }
            ],
            "output_step": "filtered",
            "output_kind": "records",
            "answer_ready": False,
            "semantic_task": "lookup",
            "schema_dependencies": ["Hotel", "price"],
        }
    ).model_dump()


def test_entity_records_specialized_filter_preserves_records_and_provenance():
    schema, graph = fixture()
    function = specialized()
    result = run_function(function, {"hotels": records(), "budget": 150}, schema, graph)
    assert result["kind"] == "records"
    assert [row["id"] for row in result["value"]] == ["h1"]
    assert "h1_price" in result["fact_ids"]
    assert "h2_price" not in result["fact_ids"]


def test_agent_can_bind_upstream_records_to_entity_records_parameter():
    schema, graph = fixture()
    function = copy_function_without_number(specialized())
    upstream = {
        "kind": "records",
        "value": records(),
        "fact_ids": ["entity:h1", "entity:h2"],
    }
    arguments, receipt = bind_arguments(
        None,
        "filter hotels",
        function,
        schema,
        graph,
        None,
        {"hotels": {"$result": "result1"}},
        {"result1": upstream},
    )
    assert arguments["hotels"][0]["id"] == "h1"
    assert receipt["result_bindings"][0]["parameter"] == "hotels"


def test_records_flow_from_upstream_function_through_agent_binding():
    schema, graph = fixture()
    upstream = s.FunctionDef.model_validate(
        {
            "id": "lookupHotels",
            "label": "Lookup hotels",
            "description": "Return observed hotel records.",
            "evidence": [{"source_id": "cell", "quote": "Hotel"}],
            "parameters": [],
            "steps": [
                {
                    "id": "hotels",
                    "operator": "lookup_entities",
                    "arguments": {"entity_types": ["Hotel"]},
                }
            ],
            "output_step": "hotels",
            "output_kind": "records",
            "answer_ready": False,
            "semantic_task": "lookup",
            "schema_dependencies": ["Hotel"],
        }
    ).model_dump()
    first = run_function(upstream, {}, schema, graph)
    assert first["kind"] == "records"
    assert first["fact_ids"]

    downstream = copy_function_without_number(specialized())
    arguments, receipt = bind_arguments(
        None,
        "filter hotels",
        downstream,
        schema,
        graph,
        None,
        {"hotels": {"$result": "result1"}},
        {"result1": first},
    )
    assert receipt["result_bindings"][0]["source_result_id"] == "result1"
    second = run_function(downstream, arguments, schema, graph)
    assert [row["id"] for row in second["value"]] == ["h1", "h2"]
    assert second["fact_ids"]


def copy_function_without_number(function):
    value = deepcopy(function)
    value["parameters"] = [
        parameter for parameter in value["parameters"] if parameter["name"] != "budget"
    ]
    value["steps"][0]["arguments"]["conditions"] = [
        {"field": "price", "minimum": 0}
    ]
    return value


def test_entity_records_reject_wrong_schema_class():
    schema, graph = fixture()
    function = specialized()
    value = records()
    value[0]["type"] = "Office"
    with pytest.raises(ValueError, match="disagrees"):
        run_function(function, {"hotels": value, "budget": 150}, schema, graph)


def test_records_output_cannot_be_answer_ready():
    function = specialized()
    function["answer_ready"] = True
    with pytest.raises(ValueError, match="answer_ready=false"):
        s.FunctionDef.model_validate(function)


def test_grounding_patterns_are_soft_observations():
    schema, _ = fixture()
    specialized_function = specialized()
    assert classify_grounding(specialized_function)["pattern"] == "specialization"

    adaptation = deepcopy(specialized_function)
    adaptation["steps"].append(
        {
            "id": "names",
            "operator": "column_values",
            "arguments": {"items": {"$step": "filtered", "path": ["entities"]}, "field": "name"},
        }
    )
    adaptation["output_step"] = "names"
    adaptation["output_kind"] = "list"
    adaptation["answer_ready"] = True
    assert classify_grounding(adaptation)["pattern"] == "adaptation"

    pipeline = s.FunctionDef.model_validate(
        {
            "id": "lookupAndFilter",
            "label": "Lookup and filter",
            "description": "Lookup hotels and filter by budget.",
            "evidence": [{"source_id": "cell", "quote": "Hotel"}],
            "parameters": [
                {"name": "budget", "kind": "number", "description": "budget"}
            ],
            "steps": [
                {
                    "id": "hotels",
                    "operator": "lookup_entities",
                    "arguments": {"entity_types": ["Hotel"]},
                },
                {
                    "id": "filtered",
                    "operator": "filter_numeric",
                    "arguments": {
                        "entities": {"$step": "hotels"},
                        "conditions": [
                            {"field": "price", "maximum": {"$param": "budget"}}
                        ],
                    },
                },
            ],
            "output_step": "filtered",
            "output_kind": "records",
            "answer_ready": False,
            "semantic_task": "lookup",
            "schema_dependencies": ["Hotel", "price"],
        }
    ).model_dump()
    observation = classify_grounding(pipeline)
    assert observation["pattern"] == "pipeline"
    assert observation["suggestion"] == "PIPELINE_COULD_SPECIALIZE_WITH_ENTITY_RECORDS"
    summary = summarize_grounding(
        [
            {"function_id": "specialized", "grounding_observation": classify_grounding(specialized_function)},
            {"function_id": "pipeline", "grounding_observation": observation},
        ]
    )
    assert summary["pattern_counts"] == {"pipeline": 1, "specialization": 1}
    assert summary["suggestion_counts"] == {
        "PIPELINE_COULD_SPECIALIZE_WITH_ENTITY_RECORDS": 1
    }
    assert summary["affects_catalog_admission"] is False


def test_portability_allows_fixed_fields_but_not_fixed_query_values():
    _, graph = fixture()
    function = specialized()
    proposal = {"upsert": [function]}
    validate_portability(proposal, graph)

    invalid = deepcopy(function)
    invalid["steps"][0]["arguments"]["conditions"][0]["maximum"] = 150
    with pytest.raises(ValueError, match="Literal filter"):
        validate_portability({"upsert": [invalid]}, graph)
