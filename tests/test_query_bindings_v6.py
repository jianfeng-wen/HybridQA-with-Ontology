import pytest

from fibo_hybridqa.query_bindings_v6 import compile_query, execute


def schema():
    return {
        "classes": [{"id": c, "parents": []} for c in ("Person", "Spell", "Club")],
        "object_properties": [
            {"id": "person", "domain": "Spell", "range": "Person"},
            {"id": "club", "domain": "Spell", "range": "Club"},
        ],
        "data_properties": [
            {"id": "country", "domain": "Club", "datatype": "string"},
            {"id": "name", "domain": "Club", "datatype": "string"},
        ],
    }


def graph():
    return {
        "entities": [{"id": "p", "class_id": "Person"}, {"id": "q", "class_id": "Person"}],
        "object_facts": [
            {"id": "a", "subject": "s1", "predicate": "person", "object": "p"},
            {"id": "b", "subject": "s1", "predicate": "club", "object": "usa"},
            {"id": "c", "subject": "s2", "predicate": "person", "object": "p"},
            {"id": "d", "subject": "s2", "predicate": "club", "object": "uk"},
            {"id": "e", "subject": "s3", "predicate": "person", "object": "q"},
            {"id": "f", "subject": "s3", "predicate": "club", "object": "other"},
        ],
        "data_facts": [
            {"id": fid, "subject": sub, "predicate": pred, "value": value}
            for fid, sub, pred, value in [
                ("u", "usa", "country", "US"),
                ("v", "uk", "country", "UK"),
                ("w", "usa", "name", "Tulsa"),
                ("x", "uk", "name", "Newcastle"),
                ("y", "other", "country", "US"),
                ("z", "other", "name", "Wrong person"),
            ]
        ],
    }


def route():
    return {
        "root": "Person",
        "selectors": [["^person", "club", "country"]],
        "output": ["^person", "club", "name"],
        "gaps": [],
    }


def test_filter_and_projection_share_the_club():
    plan = compile_query(schema(), route())
    result = execute(plan, graph(), ["US"])
    assert {r["value"] for r in result} == {"Tulsa", "Wrong person"}
    assert result[0]["fact_ids"] == ["a", "b", "u", "w"]
    assert "Newcastle" not in str(result)


def test_distinct_adoption_events_do_not_mix_name_and_year():
    sc = schema()
    sc["data_properties"] = [
        {"id": "name", "domain": "Spell", "datatype": "string"},
        {"id": "context", "domain": "Spell", "datatype": "string"},
        {"id": "year", "domain": "Spell", "datatype": "integer"},
    ]
    r = {
        "root": "Person",
        "selectors": [["^person", "name"], ["^person", "context"]],
        "output": ["^person", "year"],
        "gaps": [],
    }
    g = {
        "entities": [{"id": "p", "class_id": "Person"}],
        "object_facts": graph()["object_facts"][:1] + graph()["object_facts"][2:3],
        "data_facts": [
            {"id": f"{s}{pred}", "subject": s, "predicate": pred, "value": val}
            for s, values in [
                ("s1", ("Northern Ireland", "FIFA", 1954)),
                ("s2", ("Northern Ireland", "Home", 1970)),
            ]
            for pred, val in zip(("name", "context", "year"), values, strict=True)
        ],
    }
    plan = compile_query(sc, r)
    result = execute(plan, g, ["Northern Ireland", "FIFA"])
    assert [x["value"] for x in result] == [1954]
    assert [x["value"] for x in execute(plan, g, ["Northern Ireland", "Home"])] == [1970]


def test_empty_and_typed_literals():
    plan = compile_query(schema(), route())
    assert execute(plan, graph(), ["France"]) == []
    assert execute(plan, graph(), [True]) == []
    assert execute(plan, {**graph(), "data_facts": []}, ["US"]) == []
    with pytest.raises(ValueError, match="exactly"):
        execute(plan, graph(), [])
    with pytest.raises(ValueError, match="budget"):
        execute(plan, graph(), ["US"], max_bindings=1)


def official_function():
    from fibo_hybridqa.function_models_v4 import FunctionDef

    return FunctionDef.model_validate(
        {
            "id": "nationalClubs",
            "label": "Country clubs",
            "description": "Get clubs in selected country",
            "evidence": [{"source_id": "doc", "quote": "clubs"}],
            "parameters": [
                {
                    "name": "country",
                    "kind": "string",
                    "description": "Country",
                    "slot": {"type": "string", "description": "country"},
                }
            ],
            "steps": [
                {
                    "id": "joined",
                    "operator": "query_bindings",
                    "arguments": {
                        "root": "Person",
                        "selectors": [["^person", "club", "country"]],
                        "output": ["^person", "club", "name"],
                        "values": [{"$param": "country"}],
                    },
                }
            ],
            "output_step": "joined",
            "output_kind": "list",
            "schema_dependencies": ["Person", "person", "club", "country", "name"],
        }
    ).model_dump()


def test_official_patch_run_and_receipt():
    from fibo_hybridqa import schema_policy_v6 as policy
    from fibo_hybridqa.function_catalog_policy_v6 import accepted_execution_tests
    from fibo_hybridqa.oak_runtime_v6 import patch_functions, run_function

    sc = schema()
    for values in sc.values():
        for obj in values:
            obj.update(
                label=obj["id"], description=obj["id"], evidence=[{"source_id": "doc", "quote": "clubs"}]
            )
            if "domain" in obj:
                obj["semantic_role"] = obj["id"]
    sc = policy.check_schema(sc, {"doc": "clubs"})
    fn = official_function()
    library, _ = patch_functions(
        [], {"upsert": [fn], "tests": [], "rationale": "Shared variables"}, sc, {"doc": "clubs"}
    )
    result = run_function(library[0], {"country": "US"}, sc, graph())
    assert set(result["value"]) == {"Tulsa", "Wrong person"}
    assert "Newcastle" not in result["value"]
    assert run_function(library[0], {"country":"UK"}, sc, graph())["value"]==["Newcastle"]
    assert result["fact_ids"] and result["evidence_status"] == "source_backed"
    from fibo_hybridqa.sequential_schema_v4 import digest

    tests = [
        {"function_id": fn["id"], "status": "passed", "definition_sha256": digest(fn), "result": result}
    ]
    assert len(list(accepted_execution_tests(library, tests))) == 1
    fn["schema_dependencies"].remove("club")
    with pytest.raises(ValueError, match="dependencies"):
        patch_functions([], {"upsert": [fn], "rationale": "Invalid"}, sc, {"doc": "clubs"})


def test_official_numeric_adapter_and_subtype():
    from fibo_hybridqa.query_bindings_v6 import run_query

    sc = schema()
    sc["classes"].append({"id": "Player", "parents": ["Person"]})
    sc["data_properties"][0]["datatype"] = "integer"
    g = graph()
    g["entities"][0]["class_id"] = "Player"
    for fact in g["data_facts"]:
        if fact["predicate"] == "country":
            fact["value"] = "17"
            fact["unit"] = {"kind": "scalar", "multiplier": "1"}
    args = {**route(), "values": [17]}
    assert len(run_query(sc, g, args)) == 3
    args["values"] = [True]
    with pytest.raises(ValueError, match="Boolean"):
        run_query(sc, g, args)
    args["values"] = [17]
    g["data_facts"][0]["unit"] = {"kind": "unknown", "multiplier": "1"}
    with pytest.raises(ValueError, match="unit"):
        run_query(sc, g, args)


def test_catalog_exposure_and_parameter_portability():
    from fibo_hybridqa.matching_policy_v6 import catalog as training_catalog
    from fibo_hybridqa.operator_contracts import catalog
    from fibo_hybridqa.requirements_v2 import validate_portability

    assert "query_bindings" not in catalog()
    assert "query_bindings" in catalog(include_bindings=True)
    assert "query_bindings" in training_catalog(include_bindings=True)
    fn = official_function()
    proposal = {"upsert": [fn]}
    validate_portability(proposal, graph())
    fn["steps"][0]["arguments"]["values"] = ["US"]
    with pytest.raises(ValueError, match="portability"):
        validate_portability(proposal, graph())


def test_gap_and_wrong_path_are_not_executable():
    with pytest.raises(ValueError, match="gaps"):
        compile_query(schema(), dict(route(), gaps=["unresolved scope"]))
    with pytest.raises(ValueError):
        compile_query(schema(), dict(route(), output=["^person", "country", "name"]))
