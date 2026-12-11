import pytest

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.program_contract_v6 import validate_program


def function(last):
    evidence = [{"source_id": "cell", "quote": "Player"}]
    return s.FunctionDef.model_validate(
        {
            "id": "aggregatePattern",
            "label": "Aggregate pattern",
            "description": "Check aggregate row boundaries",
            "evidence": evidence,
            "parameters": [],
            "steps": [
                {
                    "id": "rows",
                    "operator": "lookup_entities",
                    "arguments": {"entity_types": ["Player"]},
                },
                {
                    "id": "count",
                    "operator": "aggregate_values",
                    "arguments": {
                        "items": {"$step": "rows"},
                        "request": {"operation": "count"},
                    },
                },
                last,
            ],
            "output_step": last["id"],
            "output_kind": "numeric",
            "semantic_task": "lookup",
            "schema_dependencies": ["Player"],
        }
    ).model_dump()


def test_select_value_can_unwrap_aggregate_result():
    value = function(
        {
            "id": "answer",
            "operator": "select_value",
            "arguments": {"items": {"$step": "count"}, "field": "value"},
        }
    )
    assert validate_program(value) == value


def test_aggregate_scalar_cannot_be_reused_as_filter_rows():
    value = function(
        {
            "id": "wrong",
            "operator": "filter_numeric",
            "arguments": {
                "entities": {"$step": "count"},
                "conditions": [{"field": "value", "minimum": 1}],
            },
        }
    )
    with pytest.raises(ValueError, match="needs entity/record rows, got aggregate"):
        validate_program(value)
