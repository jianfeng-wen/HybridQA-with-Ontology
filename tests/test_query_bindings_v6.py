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


def test_gap_and_wrong_path_are_not_executable():
    with pytest.raises(ValueError, match="gaps"):
        compile_query(schema(), dict(route(), gaps=["unresolved scope"]))
    with pytest.raises(ValueError):
        compile_query(schema(), dict(route(), output=["^person", "country", "name"]))
