from copy import deepcopy

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_registry_v7 import verify_catalog_on_graph


def fixture():
    evidence = [{"source_id": "cell", "quote": "Player"}]
    schema = {
        "classes": [
            {
                "id": "Player",
                "label": "Player",
                "description": "football player",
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
                "description": "player name",
                "origin": "modeling_inference",
                "evidence": evidence,
                "domain": "Player",
                "datatype": "string",
            }
        ],
        "constraints": [],
    }
    function = s.FunctionDef.model_validate(
        {
            "id": "playerName",
            "label": "Player name",
            "description": "Read one player name",
            "evidence": evidence,
            "origin": "modeling_inference",
            "parameters": [
                {
                    "name": "player",
                    "kind": "entity",
                    "class_id": "Player",
                    "description": "player",
                }
            ],
            "steps": [
                {
                    "id": "selected",
                    "operator": "lookup_entities",
                    "arguments": {"entity_ids": [{"$param": "player"}]},
                },
                {
                    "id": "rows",
                    "operator": "project_properties",
                    "arguments": {
                        "entities": {"$step": "selected"},
                        "property_names": ["name"],
                    },
                },
                {
                    "id": "names",
                    "operator": "column_values",
                    "arguments": {"items": {"$step": "rows"}, "field": "name"},
                },
            ],
            "output_step": "names",
            "output_kind": "list",
            "semantic_task": "lookup",
            "schema_dependencies": ["Player", "name"],
        }
    ).model_dump()
    return schema, function


def graph(entity_id, label):
    return {
        "context_id": "ctx:" + entity_id,
        "entities": [
            {
                "id": entity_id,
                "class_id": "Player",
                "label": label,
                "evidence": [{"source_id": "cell", "quote": label}],
            }
        ],
        "object_facts": [],
        "data_facts": [
            {
                "id": "fact:" + entity_id,
                "subject": entity_id,
                "predicate": "name",
                "value": label,
                "evidence": [{"source_id": "cell", "quote": label}],
            }
        ],
    }


def test_registry_rebinds_test_to_same_current_graph_entity():
    schema, function = fixture()
    old_graph = graph("old", "Bibo")
    current_graph = graph("new", "Bibo")
    report = verify_catalog_on_graph(
        [function],
        schema,
        current_graph,
        [
            {
                "function_id": function["id"],
                "arguments": {"player": "old"},
                "status": "passed",
                "expectation": "nonempty",
                "graph": old_graph,
            }
        ],
    )
    assert report["available_function_ids"] == [function["id"]]
    assert report["receipts"][0]["arguments"] == {"player": "new"}
    assert report["receipts"][0]["fixture_rebindings"][0]["old_id"] == "old"


def test_registry_keeps_stale_function_but_withholds_it_from_agent():
    schema, function = fixture()
    stale = deepcopy(function)
    stale["schema_dependencies"].append("RemovedClass")
    report = verify_catalog_on_graph(
        [stale],
        schema,
        graph("player", "Bibo"),
        [
            {
                "function_id": stale["id"],
                "arguments": {"player": "player"},
                "status": "passed",
            }
        ],
    )
    assert report["catalog_function_ids"] == [stale["id"]]
    assert report["available_function_ids"] == []
    assert "Stale schema dependencies" in report["receipts"][0]["error"]


def test_execution_probe_capture_keeps_initial_stage_binding():
    from pathlib import Path
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_hybridqa_function_v6 as driver

    schema, function = fixture()
    current_graph = graph("player", "Bibo")
    test = {
        "function_id": function["id"],
        "definition_sha256": s.digest(function),
        "arguments": {"player": "player"},
        "status": "passed",
        "result": {"value": ["Bibo"]},
    }
    probes = driver.execution_probes(
        {"id": "q", "question": "Who is the player?"},
        {"context_id": "ctx"},
        {"q": "Bibo"},
        {function["id"]: s.digest(function)},
        [( [function], [test], current_graph )],
    )
    assert len(probes) == 1
    assert probes[0]["arguments"] == {"player": "player"}
    assert probes[0]["graph"] == current_graph
