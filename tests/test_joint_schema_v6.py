from copy import deepcopy

import pytest

from fibo_hybridqa import joint_schema_v6 as j


def fixture():
    source = {
        "split": "train",
        "table": {
            "title": "League",
            "header_rows": [0],
            "cells": [{"id": "goals", "raw_text": "Goals", "column": 0, "row": 0}],
        },
        "paragraphs": [{"id": "bio", "text": "A player from Sweden."}],
    }
    req = {
        "task_scope": "What nationality for 17 goals?",
        "gold": "LEAK",
        "needs": [
            {
                "description": "country",
                "required": True,
                "evidence": [{"source_id": "bio", "quote": "from Sweden"}],
            }
        ],
    }
    concepts = [
        {"id": name, "definition": "one instance", "parents": [], "grain": "entity", "refs": [alias]}
        for name, alias in [("Record", "T7E0"), ("Player", "T7E1")]
    ]
    fields = [
        {"id": name, "domain": owner, "target": target, "refs": [ref], "meaning": "has " + name}
        for name, owner, target, ref in [
            ("goals", "Record", "integer", "T7E0"),
            ("scorer", "Record", "Player", "T7E0"),
            ("nationality", "Player", "string", "T7E1"),
        ]
    ]
    route = {
        "task": 7,
        "root": "Record",
        "selectors": [["goals"]],
        "output": ["scorer", "nationality"],
        "gaps": [],
    }
    return {7: (source, req)}, concepts, {"predicates": fields, "routes": [route]}


def test_source_guard():
    tasks, _, _ = fixture()
    payload, refs, _ = j.packet(tasks)
    assert "LEAK" not in str(payload)
    assert refs["T7E1"] == {"source_id": "bio", "quote": "from Sweden"}
    tasks[7][0]["split"] = "test"
    with pytest.raises(ValueError, match="Training"):
        j.packet(tasks)
    tasks[7][0]["split"] = "train"
    tasks[7][1]["needs"][0]["evidence"][0]["quote"] = "made up"
    with pytest.raises(ValueError, match="evidence"):
        j.packet(tasks)


def test_forward_inverse_and_inherited():
    tasks, concepts, design = fixture()
    _, refs, material = j.packet(tasks)
    concepts.append(dict(concepts[1], id="Forward", parents=["Player"]))
    classes = j.vocabulary({"concepts": concepts}, refs, material)
    schema = j.compile_design(design, classes, refs, material, tasks)["schema"]
    assert j.walk(schema, "Forward", ["^scorer", "goals"]) == "integer"
    assert j.walk(schema, "Record", ["scorer", "nationality"]) == "string"
    assert all(not c["primary_key"] for c in schema["classes"])


@pytest.mark.parametrize(
    "path",
    [
        ["goals", "nationality"],
        ["scorer"],
        ["nationality"],
        ["^scorer", "goals"],
        ["^goals"],
        ["missing"],
        [],
    ],
)
def test_broken_routes(path):
    tasks, concepts, design = fixture()
    _, refs, material = j.packet(tasks)
    design["routes"][0]["output"] = path
    with pytest.raises(ValueError):
        j.compile_design(design, concepts, refs, material, tasks)


def test_wrong_task_or_evidence():
    tasks, concepts, design = fixture()
    _, refs, material = j.packet(tasks)
    with pytest.raises(ValueError, match="one route"):
        j.compile_design(design, concepts, refs, material, [7, 10])
    design["predicates"][1]["refs"] = ["T10E1"]
    with pytest.raises(ValueError, match="Unknown evidence"):
        j.compile_design(design, concepts, refs, material, tasks)
    refs["T10E1"] = deepcopy(refs["T7E1"])
    with pytest.raises(ValueError, match="local evidence"):
        j.compile_design(design, concepts, refs, material, tasks)


def test_cycle_rejected():
    tasks, concepts, _ = fixture()
    _, refs, material = j.packet(tasks)
    concepts[0]["parents"] = ["Player"]
    concepts[1]["parents"] = ["Record"]
    with pytest.raises(ValueError, match="Cyclic"):
        j.vocabulary({"concepts": concepts}, refs, material)


def menu_fixture():
    tasks, concepts, design = fixture()
    _, refs, material = j.packet(tasks)
    schema = j.compile_fields(design["predicates"], concepts, refs, material)
    root = {"task": 7, "root": "Record", "filters": ["goals"], "projection": "nationality", "gaps": []}
    return schema, design["predicates"], root


def test_path_search_respects_scope_and_depth():
    schema, predicates, _ = menu_fixture()
    assert j.paths(schema, predicates, 8, "Record") == {}
    assert len(j.paths(schema, predicates, 7, "Record", depth=0)) == 1
    options = j.paths(schema, predicates, 7, "Player")
    assert any(x["steps"] == ["^scorer", "goals"] for x in options.values())
    assert all(j.walk(schema, "Player", x["steps"]) == x["type"] for x in options.values())
    assert len(j.paths(schema, predicates, 7, "Player", limit=1)) == 1


def test_distinct_participants_can_share_a_terminal_name():
    classes = ["Ground", "Team", "Coach", "Person", "Career"]
    relations = [
        ("home", "Team", "Ground"),
        ("coach", "Team", "Coach"),
        ("person", "Coach", "Person"),
        ("career", "Person", "Career"),
        ("former", "Career", "Team"),
    ]
    schema = {
        "classes": [{"id": k, "parents": []} for k in classes],
        "object_properties": [{"id": pid, "domain": a, "range": b} for pid, a, b in relations],
        "data_properties": [
            {"id": "name", "domain": "Team", "datatype": "string"},
            {"id": "country", "domain": "Career", "datatype": "string"},
        ],
    }
    refs = [
        {"id": p["id"], "refs": ["T35E1"]} for p in schema["object_properties"] + schema["data_properties"]
    ]
    root = {"root": "Ground", "task": 35, "filters": ["country"], "projection": "name", "gaps": []}
    options = j.query_options(j.menu_for(schema, refs, root), "Which former club?")
    labels = [p["steps"] for p in options["output_options"].values()]
    former = ["^home", "coach", "person", "career", "former", "name"]
    assert ["^home", "name"] in labels and former in labels
    assert all(p["steps"][-1] == "country" for p in options["filter_options"]["country"].values())
    assert all(p["steps"] != former for p in j.paths(schema, refs, 35, "Ground", depth=4).values())


def test_menu_rejects_disconnected_domain_and_answer_leakage():
    schema, predicates, root = menu_fixture()
    with pytest.raises(ValueError, match="Separate"):
        j.menu_for(schema, predicates, dict(root, filters=["nationality"]))
    with pytest.raises(ValueError, match="Missing"):
        j.menu_for(schema, predicates, dict(root, filters=[]))
    predicates[1]["refs"] = ["T8E1"]
    with pytest.raises(ValueError, match="cannot reach"):
        j.menu_for(schema, predicates, root)
    menu = j.available_menu(schema, predicates, root)
    assert menu["gaps"] == ["Unreachable output: nationality"]
    assert menu["projection"] is None and root["projection"] == "nationality"


def test_resolve_and_abstain():
    schema, predicates, root = menu_fixture()
    menus = {7: j.menu_for(schema, predicates, root)}
    route = {"task": 7, "selectors": ["T7P0"], "output": "T7P1", "gaps": []}

    def resolve(**kw):
        return j.resolve({"routes": [dict(route, **kw)]}, menus)[0]

    assert resolve()["output"] == ["scorer", "nationality"]
    for change in (
        {"selectors": ["T7P1"]},
        {"output": "T7P0"},
        {"output": "T8P0"},
    ):
        with pytest.raises(ValueError):
            resolve(**change)
    assert resolve(output=None, gaps=["uncertain"])["output"] == []
    assert resolve(output=None)["gaps"] == ["Unselected terminal: nationality"]
    assert resolve(selectors=[])["gaps"] == ["Unselected terminal: goals"]
    menus[7]["gaps"] = ["missing scope"]
    assert resolve()["gaps"] == ["missing scope"]


def test_quality_audit_does_not_count_class_citations_as_property_coverage():
    tasks, concepts, design = fixture()
    source, req = tasks[7]
    req["task_scope"] = "Who played for Rangers against Northern Ireland?"
    source["table"]["cells"].append({"column": 1, "id": "season", "row": 0, "raw_text": "Season"})
    _, refs, material = j.packet(tasks)
    concepts.append(dict(concepts[1], id="Unused", refs=["T7E1"]))
    design["predicates"][-1].update(id="personRangersRole", refs=["T7E2"])
    schema = j.compile_fields(design["predicates"], concepts, refs, material)
    report = j.quality(schema, tasks)
    assert j.parameter_phrases(req["task_scope"]) == ["Rangers", "Northern Ireland"]
    assert report["unused_classes"] == ["Unused"]
    assert report["tasks"][7] == {
        "missing_columns": [1],
        "parameter_mentions": {"personRangersRole": "Rangers"},
    }


def test_three_stage_build_and_cache(tmp_path):
    import json

    tasks, concepts, design = fixture()

    class Client:
        def __init__(self):
            self.env = {"OPENAI_MODEL": "fake"}

        protocol = "test"
        calls = 0

        def complete(self, prompt, payload):
            self.calls += 1
            assert "LEAK" not in str(payload)
            return (
                json.dumps(
                    {
                        "Vocabulary": {"concepts": concepts},
                        "Fields": {
                            "predicates": design["predicates"],
                            "roots": [
                                {
                                    "task": 7,
                                    "root": "Record",
                                    "filters": ["goals"],
                                    "projection": "nationality",
                                    "gaps": [],
                                }
                            ],
                        },
                        "Choices": {
                            "routes": [{"task": 7, "selectors": ["T7P0"], "output": "T7P1", "gaps": []}]
                        },
                    }[payload["output_schema"]["title"]]
                ),
                {},
                "stop",
            )

    client = Client()
    result = j.build(client, tasks, tmp_path)
    assert result["routes"] == design["routes"]
    assert j.build(client, tasks, tmp_path) == result
    assert client.calls == 3


def test_missing_range_requires_an_evidence_backed_declaration():
    tasks, concepts, d = fixture()
    _, refs, material = j.packet(tasks)
    d["predicates"][-1]["target"] = "Country"
    with pytest.raises(ValueError, match="additional_concepts"):
        j.compile_fields(d["predicates"], concepts, refs, material)
    concepts.append(dict(concepts[-1], id="Country"))
    sc = j.compile_fields(d["predicates"], concepts, refs, material)
    assert sc["object_properties"][-1]["range"] == "Country"
