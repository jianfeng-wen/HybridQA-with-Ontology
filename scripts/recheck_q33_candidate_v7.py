"""Offline candidate-function recheck for the Railway City composition gap."""
from argparse import ArgumentParser
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiment_data_hybridqa_v1 import load_inputs
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.graph_merge_v7 import materialize_primary_key_labels
from fibo_hybridqa.oak_runtime_v6 import run_function


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GRAPH = (
    ROOT
    / "outputs/chunked_build_pilot_v7_20261211/offline_rebuild_q33_identity_fix.json"
)


def candidate():
    evidence = [
        {
            "source_id": "hybridqa:train:2009_Sudan_Premier_League_0:passage:58c7cce1efb3992223d3",
            "quote": "Atbara is also known as the Railway City",
        },
        {
            "source_id": "hybridqa:train:2009_Sudan_Premier_League_0:passage:f1d0c9731e6b6c52d8a9",
            "quote": "is the home stadium of Amal Atbara",
        },
    ]
    return s.FunctionDef.model_validate(
        {
            "id": "club_by_settlement_nickname_via_stadium",
            "label": "Club at stadium in settlement identified by nickname",
            "description": (
                "Resolve a Settlement by nickname, traverse to its stadium, "
                "then return clubs for which that stadium is the home ground."
            ),
            "evidence": evidence,
            "origin": "modeling_inference",
            "parameters": [
                {
                    "name": "settlement_nickname",
                    "kind": "string",
                    "description": "Settlement nickname",
                    "slot": {
                        "type": "string",
                        "description": "Settlement nickname",
                    },
                }
            ],
            "steps": [
                {
                    "id": "settlements",
                    "operator": "lookup_entities",
                    "arguments": {
                        "entity_types": ["Settlement"],
                        "property_filters": {
                            "settlement_nickname": {
                                "$param": "settlement_nickname"
                            }
                        },
                        "fuzzy": False,
                    },
                },
                {
                    "id": "settlement_ids",
                    "operator": "select_ids",
                    "arguments": {"items": {"$step": "settlements"}},
                },
                {
                    "id": "stadiums",
                    "operator": "traverse_relations",
                    "arguments": {
                        "start_entity_ids": {"$step": "settlement_ids"},
                        "relation_types": ["stadium_located_in"],
                        "direction": "incoming",
                        "max_hops": 1,
                        "include_starting_entities": False,
                    },
                },
                {
                    "id": "stadium_ids",
                    "operator": "select_ids",
                    "arguments": {"items": {"$step": "stadiums"}},
                },
                {
                    "id": "clubs",
                    "operator": "traverse_relations",
                    "arguments": {
                        "start_entity_ids": {"$step": "stadium_ids"},
                        "relation_types": ["stadium_home_of"],
                        "direction": "outgoing",
                        "max_hops": 1,
                        "include_starting_entities": False,
                    },
                },
                {
                    "id": "club_names",
                    "operator": "project_properties",
                    "arguments": {
                        "entities": {"$step": "clubs"},
                        "property_names": ["club_name"],
                    },
                },
                {
                    "id": "names_present",
                    "operator": "filter_categorical",
                    "arguments": {
                        "entities": {"$step": "club_names"},
                        "conditions": [
                            {
                                "field": "club_name",
                                "values": [None],
                                "exclude": True,
                            }
                        ],
                    },
                },
                {
                    "id": "name_values",
                    "operator": "column_values",
                    "arguments": {
                        "items": {"$step": "names_present"},
                        "field": "club_name",
                    },
                },
            ],
            "output_step": "name_values",
            "output_kind": "list",
            "answer_ready": True,
            "semantic_task": "list",
            "schema_dependencies": [
                "Settlement",
                "Stadium",
                "FootballClub",
                "settlement_nickname",
                "stadium_located_in",
                "stadium_home_of",
                "club_name",
            ],
        }
    ).model_dump()


def main():
    parser = ArgumentParser()
    parser.add_argument("--graph-report", type=Path, default=DEFAULT_GRAPH)
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            ROOT
            / "outputs/chunked_build_pilot_v7_20261211/q33_candidate_function_recheck.json"
        ),
    )
    args = parser.parse_args()
    report = json.loads(args.graph_report.read_text(encoding="utf-8"))
    graph = report["graph"]
    sources, questions, gold, _ = load_inputs("train")
    question = questions[32]
    source = sources[question["context_id"]]
    schema = json.loads(
        (
            ROOT
            / "outputs/hybridqa_football_35_15_v6/train/schema_final.json"
        ).read_text(encoding="utf-8")
    )
    materialize_primary_key_labels(graph, schema, source, graph["merge_ledger"])
    function = candidate()
    proposal = {
        "upsert": [function],
        "remove_ids": [],
        "tests": [
            {
                "function_id": function["id"],
                "arguments": {"settlement_nickname": "Railway City"},
                "purpose": "Nickname to home stadium club",
                "expectation": "nonempty",
            }
        ],
        "rationale": "Compose nickname, stadium location and home-team traversal",
    }
    s.patch_functions([], proposal, schema, s.source_material(source))
    result = run_function(
        function, {"settlement_nickname": "Railway City"}, schema, graph
    )
    output = {
        "graph": graph,
        "function": function,
        "result": result,
        "gold": gold[question["id"]],
    }
    s.save(args.output, output)
    print(json.dumps({"value": result["value"], "fact_ids": result["fact_ids"]}))


if __name__ == "__main__":
    main()
