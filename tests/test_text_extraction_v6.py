from copy import deepcopy

import pytest

from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa.text_extraction_v6 import compile_extraction, source_view


def case():
    src = {
        "context_id": "c",
        "table": {"cells": [{"id": "c1", "raw_text": "Lee", "links": ["p"]}]},
        "paragraphs": [
            {
                "id": "p1",
                "wiki_id": "p",
                "kind": "linked_passage",
                "linked_cells": ["c1"],
                "text": "Lee is Irish. He played for Tulsa. He did not manage Tulsa.",
            }
        ],
    }
    evidence = [{"source_id": "p1", "quote": "Lee"}]

    def e(pid, **kw):
        return dict(id=pid, label=pid, description=pid, evidence=evidence, **kw)

    sc = policy.Schema.model_validate(
        {
            "classes": [e("Person"), e("Team")],
            "data_properties": [
                e("nationality", domain="Person", datatype="string", semantic_role="nationality")
            ],
            "object_properties": [e("playedFor", domain="Person", range="Team", semantic_role="playing")],
        }
    ).model_dump()
    view = source_view(src, "p1")
    value = {
        "entities": [
            {"id": "lee", "class_id": "Person", "label": "Lee", "refs": ["M0"]},
            {"id": "tulsa", "class_id": "Team", "label": "Tulsa", "refs": ["S1"]},
        ],
        "claims": [
            {
                "subject": "lee",
                "predicate": "nationality",
                "object": None,
                "value": "Irish",
                "sentence": "S0",
                "quote": "Lee is Irish.",
            },
            {
                "subject": "lee",
                "predicate": "playedFor",
                "object": "tulsa",
                "value": None,
                "sentence": "S1",
                "quote": "He played for Tulsa.",
            },
        ],
        "review": [
            {"sentence": f"S{i}", "status": status, "gaps": gaps, "reason": "review"}
            for i, status, gaps in [
                (0, "mapped", []),
                (1, "mapped", []),
                (2, "schema_gap", ["No declared way to preserve negated coaching relation"]),
            ]
        ],
    }
    return src, sc, view, value


def test_graph_and_sentence_provenance():
    src, sc, view, value = case()
    output = compile_extraction(value, sc, src, view)
    assert output["sentence_claim_counts"] == {"S0": 1, "S1": 1, "S2": 0}
    assert output["graph"]["data_facts"][0]["value"] == "Irish"
    assert len(output["graph"]["object_facts"]) == 1
    assert not output["semantics_verified"]
    assert value["entities"][0]["id"] == "lee"


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "duplicate",
        "unquoted",
        "wrong_subject",
        "wrong_range",
        "unknown_ref",
        "gapless",
        "mapped_without_fact",
    ],
)
def test_reject_unsupported_structure(fault):
    src, sc, view, v = case()
    if fault == "missing":
        v["review"].pop()
    elif fault == "duplicate":
        v["review"][1] = deepcopy(v["review"][0])
    elif fault == "unquoted":
        v["claims"][0]["value"] = "Canadian"
    elif fault == "wrong_subject":
        v["claims"][0]["subject"] = "tulsa"
    elif fault == "wrong_range":
        v["claims"][1]["object"] = "lee"
    elif fault == "unknown_ref":
        v["entities"][0]["refs"] = ["S99"]
    elif fault == "gapless":
        v["review"][2]["gaps"] = []
    else:
        v["review"][2].update(status="mapped", gaps=[])
    with pytest.raises(ValueError):
        compile_extraction(v, sc, src, view)


def test_page_scope_requires_reciprocal_link():
    src, _, _, _ = case()
    src["table"]["cells"][0]["links"] = []
    with pytest.raises(ValueError, match="reciprocal"):
        source_view(src, "p1")


def test_punctuation_is_restored_without_changing_words():
    src, sc, view, v = case()
    src["paragraphs"][0]["text"] = "Lee is Irish . He played for Tulsa. He did not manage Tulsa."
    view = source_view(src, "p1")
    result = compile_extraction(v, sc, src, view)
    assert result["graph"]["data_facts"][0]["evidence"][0]["quote"] == "Lee is Irish ."
    assert v["claims"][0]["quote"] == "Lee is Irish."


def test_same_page_scoped_ids_are_not_shared_between_sources():
    src, sc, view, v = case()
    a = compile_extraction(v, sc, src, view)["graph"]["entities"][0]["id"]
    src["context_id"] = "different"
    b = compile_extraction(v, sc, src, view)["graph"]["entities"][0]["id"]
    assert a != b


def test_one_association_does_not_silently_combine_two_teams():
    src, sc, view, v = case()
    sc["classes"].append(dict(sc["classes"][0], id="Spell"))
    sc["object_properties"].append(dict(sc["object_properties"][0], id="spellTeam", domain="Spell"))
    v["entities"].append({"id": "spell", "label": "association", "class_id": "Spell", "refs": ["S1"]})
    v["entities"].append({"id": "other", "label": "Tulsa", "class_id": "Team", "refs": ["S1"]})
    for target in ("tulsa", "other"):
        v["claims"].append(
            {
                "subject": "spell",
                "predicate": "spellTeam",
                "object": target,
                "value": None,
                "sentence": "S1",
                "quote": "He played for Tulsa.",
            }
        )
    with pytest.raises(ValueError, match="Split"):
        compile_extraction(v, sc, src, view)


def episode_case():
    from fibo_hybridqa.text_episodes_v6 import validate_plan

    src, sc, _, value = case()
    src["paragraphs"][0]["text"] = "Lee is Irish. He played for Tulsa in 2001. He did not manage Tulsa."
    view = source_view(src, "p1")
    value["claims"][1]["quote"] = "He played for Tulsa in 2001."
    sc["classes"].append(dict(sc["classes"][0], id="Spell"))
    sc["object_properties"].extend(
        [
            dict(sc["object_properties"][0], id="spellPerson", domain="Spell", range="Person"),
            dict(sc["object_properties"][0], id="spellTeam", domain="Spell", range="Team"),
        ]
    )
    sc["data_properties"].append(dict(sc["data_properties"][0], id="spellPeriod", domain="Spell"))
    episode = {
        "id": "ep1",
        "role": "playing",
        "person": {"sentence": "M0", "quote": "Lee"},
        "organization": {"sentence": "S1", "quote": "Tulsa"},
        "relation": {"sentence": "S1", "quote": "He played for Tulsa"},
        "antecedents": ["M0", "S1"],
        "times": [{"sentence": "S1", "quote": "2001"}],
        "class_id": "Spell",
        "person_property": "spellPerson",
        "organization_property": "spellTeam",
        "period_property": "spellPeriod",
        "gaps": [],
    }
    plan = validate_plan({"episodes": [episode], "unresolved": []}, sc, view)
    return src, sc, view, value, plan


@pytest.mark.parametrize(
    "fault", ["quote", "antecedent", "role_domain", "time_domain", "missing_time_gap", "pronoun"]
)
def test_episode_plan_rejects_invalid_bindings(fault):
    from fibo_hybridqa.text_episodes_v6 import validate_plan

    _, sc, view, _, plan = episode_case()
    e = plan["episodes"][0]
    if fault == "quote":
        e["times"][0]["quote"] = "2002"
    elif fault == "antecedent":
        e["antecedents"] = ["S1"]
    elif fault == "role_domain":
        e["person_property"] = "playedFor"
    elif fault == "time_domain":
        e["period_property"] = "nationality"
    elif fault == "pronoun":
        e["person"] = {"sentence": "S1", "quote": "He"}
    else:
        e["period_property"] = None
    with pytest.raises(ValueError):
        validate_plan(plan, sc, view)


def test_guided_extraction_checks_exact_actor_and_time():
    from fibo_hybridqa.text_episodes_v6 import validate_guided

    src, sc, view, v, plan = episode_case()
    v["entities"].append({"id": "ep1", "label": "association", "class_id": "Spell", "refs": ["S1"]})
    for predicate, obj, val in [
        ("spellPerson", "lee", None),
        ("spellTeam", "tulsa", None),
        ("spellPeriod", None, "2001"),
    ]:
        v["claims"].append(
            {
                "subject": "ep1",
                "predicate": predicate,
                "object": obj,
                "value": val,
                "sentence": "S1",
                "quote": "He played for Tulsa in 2001.",
            }
        )
    result = validate_guided(v, sc, src, view, plan)
    assert any(x["value"] == "2001" for x in result["graph"]["data_facts"])
    without = deepcopy(v)
    without["claims"].pop()
    with pytest.raises(ValueError, match="lost"):
        validate_guided(without, sc, src, view, plan)
    wrong = deepcopy(v)
    wrong["claims"][-3]["object"] = "tulsa"
    with pytest.raises(ValueError):
        validate_guided(wrong, sc, src, view, plan)


def test_unbound_organization_is_an_explicit_gap():
    from fibo_hybridqa.text_episodes_v6 import validate_plan

    _, sc, view, _, plan = episode_case()
    e = plan["episodes"][0]
    e.update(
        organization=None,
        class_id=None,
        person_property=None,
        organization_property=None,
        period_property=None,
        gaps=["No organization"],
    )
    assert validate_plan(plan, sc, view)["episodes"][0]["organization"] is None
    e["class_id"] = "Spell"
    with pytest.raises(ValueError, match="named organization"):
        validate_plan(plan, sc, view)


def test_recover_actor_reference_only_from_an_explicit_antecedent():
    from fibo_hybridqa.text_episodes_v6 import validate_plan

    _, sc, view, _, plan = episode_case()
    e = plan["episodes"][0]
    e["person"]["sentence"] = "S1"
    fixed = validate_plan(plan, sc, view)
    assert fixed["episodes"][0]["person"]["sentence"] == "M0"
    assert e["person"]["sentence"] == "S1"
    e["antecedents"] = ["S1"]
    with pytest.raises(ValueError):
        validate_plan(plan, sc, view)


def test_episode_validation_is_independent_of_class_and_predicate_names():
    from fibo_hybridqa.text_episodes_v6 import validate_plan

    _, sc, view, _, plan = episode_case()
    names = {
        "Spell": "Appointment",
        "spellPerson": "actor",
        "spellTeam": "organization",
        "spellPeriod": "period",
    }
    for group in sc.values():
        for item in group:
            for key in ("id", "domain", "range"):
                if key in item:
                    item[key] = names.get(item[key], item[key])
    e = plan["episodes"][0]
    for key in ("class_id", "person_property", "organization_property", "period_property"):
        e[key] = names[e[key]]
    result = validate_plan(plan, sc, view)
    assert result["episodes"][0]["class_id"] == "Appointment"
