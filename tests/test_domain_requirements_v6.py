import json
from copy import deepcopy

import pytest

from fibo_hybridqa import domain_requirements_v6 as domain
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.domain_kernel_v6 import domain_sample
from fibo_hybridqa.requirements_v6 import analyze


def example(i):
    cells = [
        {"id": f"{i}:{r}:{j}", "row": r, "column": j, "raw_text": text, "links": []}
        for r, row in enumerate([["Player", "Goals"], [f"Name{i}", "17"], ["Other", ""]])
        for j, text in enumerate(row)
    ]
    return {
        "split": "train",
        "context_id": str(i),
        "table": {"title": "League", "url": "url", "header_rows": [0], "cells": cells},
        "paragraphs": [
            {
                "id": f"{i}:bio",
                "source_uid": "person",
                "kind": "linked_passage",
                "text": "Person A played. Person A was French.",
                "wiki_id": "person",
                "linked_cells": [f"{i}:1:0"],
            }
        ],
    }


def task(i):
    return {
        "id": i,
        "competency_question": "What nationality has the scorer?",
        "row_grain": "season record",
        "evidence_bridge": "Read the biography.",
        "return_concept": "nationality",
        "counterexample": "Joint top scorers.",
    }


def draft(indices):
    return {
        "distinction": "Playing and coaching differ.",
        "hierarchy_hypothesis": {"subclass": "Player", "superclass": "Person"},
        "typed_relation_hypothesis": {"domain": "Player", "predicate": "plays for", "range": "Club"},
        "tasks": [task(i) for i in indices],
    }


def inputs():
    return (
        {str(i): example(i) for i in range(1, 11)},
        [
            {
                "context_id": str(i),
                "question": f"Which nationality for 17 goals in league {i}?",
                "gold": "SECRET",
            }
            for i in range(1, 11)
        ],
    )


def intent():
    return {
        "competency_question": "What nationality is associated with a given goal count?",
        "answer_kind": "text",
        "reasoning_pattern": "join",
        "query_slots": [{"name": "count", "kind": "number", "query_quote": "17", "description": "goals"}],
    }


def local():
    return {
        "limitations": [],
        "needs": [
            {"id": "n1", "kind": "constraint", "description": "goal count", "evidence": ["R1C1"]},
            {"id": "n2", "kind": "attribute", "description": "nationality", "evidence": ["P0S1"]},
        ],
        "competency": {
            "selector_needs": ["n1"],
            "bridge_needs": [],
            "output_needs": ["n2"],
        },
    }


class Fake:
    protocol = "local"

    def __init__(self):
        self.env = {"OPENAI_MODEL": "test"}
        self.calls = []

    def complete(self, prompt, data):
        self.calls.append(data)
        if "competency_tasks" in data:
            return json.dumps(draft([item["id"] for item in data["competency_tasks"]])), {}, "stop"
        if "question" in data:
            return json.dumps(intent()), {}, "stop"
        return json.dumps(local()), {}, "stop"


def test_training_only_batch_and_resume(tmp_path):
    client = Fake()
    sources, questions = inputs()
    groups = domain.batches([9, 10, 7], 2)
    assert groups == [[9, 10], [7]]

    def run():
        return domain.prepare(client, "prompt", tmp_path, sources, questions, groups)

    tasks = run()
    assert len(client.calls) == 2
    assert tasks[9]["packet_sha256"] == tasks[10]["packet_sha256"]
    assert tasks[9]["domain_spec"]["focus"]["id"] == 9
    assert "tasks" not in tasks[9]["domain_spec"]
    assert "SECRET" not in str(client.calls)
    assert "Name9" not in str(client.calls)
    assert "league 1?" not in str(client.calls)
    assert run() == tasks and len(client.calls) == 2
    questions[8]["question"] = "changed"
    with pytest.raises(ValueError, match="Changed domain"):
        run()
    sources["9"]["split"] = "test"
    with pytest.raises(ValueError, match="training"):
        run()


@pytest.mark.parametrize("field", ["competency_question", "counterexample"])
def test_reject_wrong_member_and_denied_focus(tmp_path, field):
    with pytest.raises(ValueError, match="ordered"):
        domain.validate_domain(draft([2, 1]), [1, 2])
    with pytest.raises(ValueError, match="distinct"):
        domain.batches([1, 1], 2)
    client = Fake()
    result = draft([1])
    result["tasks"][0][field] = "Who scored the most goals?"
    client.complete = lambda *_: (json.dumps(result), {}, "stop")
    packet = domain.prepare(client, "prompt", tmp_path, *inputs(), [[1]])[1]["domain_spec"]
    assert packet["focus"] is None and packet["excluded_reason"] == "unexpected_ranking"


def test_shared_advice_is_screened_per_field():
    spec = {"competency_tasks": [{"table": "League scoring records"}]}
    raw = draft([1])
    raw["distinction"] = "The 2009 league has teams."
    raw["hierarchy_hypothesis"]["superclass"] = "Nation -> Stadium"
    kept, excluded = domain.screen_shared(raw, spec)
    assert kept == {"typed_relation_hypothesis": raw["typed_relation_hypothesis"]}
    assert set(excluded) == {"distinction", "hierarchy_hypothesis"}
    raw.update(distinction="Use League scoring records.", typed_relation_hypothesis=None)
    raw["hierarchy_hypothesis"]["superclass"] = "player"
    assert domain.screen_shared(raw, spec) == (
        {},
        {"distinction": "table_title", "hierarchy_hypothesis": "self_subclass"},
    )


def test_local_evidence_round_trip_including_cached_response(tmp_path):
    source = example(1)
    original = deepcopy(source)
    client = Fake()
    args = (client, "prompt", "task", "Who scored 17 goals?", source, tmp_path)
    result, key = analyze(*args, domain_spec={"focus": task(1)})
    assert analyze(*args, domain_spec={"focus": task(1)}) == (result, key)
    assert len(client.calls) == 2
    assert not {"domain_spec", "round_sample", "numeric_matches"} & client.calls[0].keys()
    assert result["needs"][1]["evidence"] == [{"source_id": "1:bio", "quote": "Person A was French."}]
    assert client.calls[1]["numeric_matches"][0]["source_id"] == "R1C1"
    assert result["competency"]["numeric_candidates"][0]["headers"] == [
        {"source_id": "1:0:1", "quote": "Goals"}
    ]
    assert source == original
    assert client.calls[1]["round_sample"]["sampled_source"]["sample_rows"][0]["cells"][1][
        "column_headers"
    ] == ["Goals"]


def test_address_contract_shows_only_available_cells_and_sentences():
    source = example(1)
    _, _, refs = domain.reference_view(domain_sample(source), source, [])
    contract = domain.local_contract(refs)
    aliases = contract.model_json_schema()["$defs"]["AddressedNeed"]["properties"]["evidence"]
    assert aliases["items"]["enum"] == sorted(refs)
    assert contract.model_validate(local()).needs[1].evidence == ["P0S1"]
    value = local()
    value["needs"][1]["evidence"] = ["R10S0"]
    with pytest.raises(ValueError):
        contract.model_validate(value)
    assert domain.local_contract({str(i): {} for i in range(513)}) is domain.LocalRequirements


def test_numeric_header_requires_selector_binding():
    source = example(1)
    candidates = domain.numeric_candidates(source, domain.numeric_matches(source, "17 goals"))
    req = {"competency": dict(local()["competency"], numeric_candidates=candidates)}
    schema = {"data_properties": [{"id": "goals", "evidence": candidates[0]["headers"]}]}
    coverage = [{"requirement_id": "n2", "schema_ids": ["goals"]}]
    assert domain.numeric_bindings(req, schema, coverage)[0]["selector_properties"] == []
    coverage[0]["requirement_id"] = "n1"
    assert domain.numeric_bindings(req, schema, coverage) == [
        {"source_id": "1:1:1", "selector_properties": ["goals"]}
    ]


def test_default_requirements_keep_the_original_single_request(tmp_path):
    original = example(1)
    question = "Who scored 17 goals?"
    expected = {
        "task_scope": question,
        "answer_kind": "text",
        "query_slots": intent()["query_slots"],
        "reasoning_pattern": "join",
        "limitations": [],
        "needs": [
            dict(local()["needs"][0], required=True, evidence=[{"source_id": "1:1:1", "quote": "17"}])
        ],
    }
    client = Fake()

    def respond(prompt, payload):
        client.calls.append(payload)
        assert prompt == "legacy"
        assert payload["output_schema"]["title"] == "Requirements"
        assert payload["round_sample"] == {"question": question, "sampled_source": domain_sample(original)}
        assert not {"question_intent", "domain_spec", "numeric_matches"} & payload.keys()
        return json.dumps(expected), {}, "stop"

    client.complete = respond
    actual, _ = analyze(client, "legacy", "task", question, original, tmp_path)
    assert actual == expected and len(client.calls) == 1


def test_local_preview_reads_only_training_inputs(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import preview_domain_requirements_v6 as preview

    prepared = tmp_path / "prepared"
    train = prepared / "train"
    train.mkdir(parents=True)
    question = {"context_id": "1", "id": "q", "question": "Who scored 17 goals?"}
    files = {"questions.jsonl": question, "sources.jsonl": example(1)}
    for name, record in files.items():
        (train / name).write_text(json.dumps(record) + "\n", encoding="utf-8")
    hashes = {name: preview.sha(train / name) for name in files}
    s.save(prepared / "selection_manifest.json", {"splits": {"train": {"file_hashes": hashes}}})
    monkeypatch.setattr(preview, "PREPARED", prepared)
    monkeypatch.setattr(preview, "LocalClient", Fake)
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="Probe training"):
        preview.run(out, [1], 1, [2])
    with pytest.raises(ValueError, match="corresponding local probe"):
        preview.run(out, [1], 1, [], [1])
    preview.run(out, [1], 1, [1])
    result = domain.read(out / "summary.json")
    assert result["attempts"] == result["model_requests"] == 3
    assert result["resume_equal"] and not result["rejected"]
    with pytest.raises(FileExistsError):
        preview.run(out, [1], 1, [1])
    events = []

    class Remote(Fake):
        def __init__(self, config):
            super().__init__()
            events.append(config)

        def close(self):
            events.append("closed")

    monkeypatch.setattr(preview, "LocalClient", lambda: pytest.fail("Unexpected local fallback"))
    monkeypatch.setattr(preview, "role_environment", lambda role: role)
    monkeypatch.setattr(preview, "ModelClient", Remote)
    preview.run(tmp_path / "api", [1], 1, [1], api=True)
    assert events == ["main", "closed"]
    (train / "sources.jsonl").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Changed training material"):
        preview.run(tmp_path / "different", [1], 1, [1])


@pytest.mark.parametrize("issue", ["unseen", "unknown", "missing", "ranking", "unasked", "optional"])
def test_invalid_competency_bindings(issue):
    value = local()
    plan = intent()
    source = example(1)
    q = "Who scored 17 goals?"
    _, _, refs = domain.reference_view(domain_sample(source), source, domain.numeric_matches(source, q))
    if issue == "unseen":
        value["needs"][0]["evidence"] = ["R2C1"]
    elif issue == "unknown":
        value["competency"]["selector_needs"] = ["bad"]
    elif issue == "missing":
        plan["query_slots"] = []
    elif issue == "ranking":
        plan["competency_question"] = "Who scored the most goals?"
    elif issue == "optional":
        value["needs"][1]["required"] = False
    else:
        plan["competency_question"] = "Who scored 12 goals?"
    with pytest.raises(ValueError):
        domain.validate_local(value, lambda v: v, q, plan, refs)


def test_reused_evidence_cannot_alone_justify_a_change():
    old = {"id": "Player", "label": "Player", "evidence": [{"source_id": "old", "quote": "Person"}]}
    source = example(1)

    def check(obj):
        domain.guard_evidence({"classes": [old]}, {"classes_upsert": [obj]}, source)

    check(old)
    changed = dict(old, label="Scorer")
    with pytest.raises(ValueError):
        check(changed)
    current = {"source_id": "1:0:0", "quote": "Player"}
    check(dict(changed, evidence=[*old["evidence"], current]))
    with pytest.raises(ValueError):
        check(dict(old, id="Other", evidence=[*old["evidence"], current]))


def test_recover_only_unique_original_punctuation_spacing():
    text = "Born December 20 , 1984 at F.C ."
    assert domain.exact_span(text, "20, 1984 at F.C.") == "20 , 1984 at F.C ."
    assert domain.exact_span("Club . Club .", "Club.") == "Club."
    assert domain.exact_span("1 ,000", "1,000") == "1,000"
    assert domain.exact_span("17 goals .", "18 goals.") == "18 goals."


def test_goal_count_cannot_justify_class_cardinality():
    constraint = {"id": "minimum", "evidence": [{"source_id": "1:1:1", "quote": "17"}]}
    with pytest.raises(ValueError, match="Data rows alone"):
        domain.guard_evidence({"constraints": []}, {"constraints_upsert": [constraint]}, example(1))


def test_biography_cannot_establish_cardinality():
    source = example(1)
    ref = {"source_id": "1:bio", "quote": "Person A was French."}
    constraint = {"id": "one", "kind": "exact_cardinality", "evidence": [ref]}
    patch = {"constraints_upsert": [constraint]}
    with pytest.raises(ValueError, match="quantified general rule"):
        domain.guard_evidence({"constraints": []}, patch, source)
    ref["quote"] = "Each entry must identify exactly one team."
    source["paragraphs"][0]["text"] = ref["quote"]
    domain.guard_evidence({"constraints": []}, patch, source)


def test_bound_coverage_contract():
    from fibo_hybridqa.requirements_v6 import Draft

    contract = domain.bound_contract(Draft, local(), "coverage")
    shape = contract.model_json_schema()
    coverage = shape["properties"]["coverage"]
    assert coverage["minItems"] == coverage["maxItems"] == 2
    assert shape["$defs"]["BoundCoverage"]["properties"]["requirement_id"]["enum"] == ["n1", "n2"]
    item = contract.model_fields["coverage"].annotation.__args__[0]
    with pytest.raises(ValueError, match="requirement_id"):
        item(requirement_id="n3", status="unsupported", reason="No evidence")


def test_resume_rejects_changed_competency(tmp_path):
    result = {"domain_packet_sha256": "batch"}
    for k in ["requirements", "competency_audit"]:
        s.save(tmp_path / (k + ".json"), {})
        result[k + "_sha256"] = s.digest({})
    domain.verify_checkpoint(tmp_path, result, {"packet_sha256": "batch"})
    s.save(tmp_path / "competency_audit.json", {"changed": True})
    with pytest.raises(ValueError, match="competency_audit"):
        domain.verify_checkpoint(tmp_path, result, {"packet_sha256": "batch"})


def test_training_driver_applies_local_guidance_and_resumes(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_hybridqa_function_v6 as driver

    calls = []

    class Client(Fake):
        def __init__(self, _):
            super().__init__()

        def close(self):
            pass

        def complete(self, prompt, data):
            title = data["output_schema"]["title"]
            calls.append(title)
            if title != "BoundDraft":
                return super().complete(prompt, data)
            assert data["requirements"]["competency"]["output_needs"] == ["n2"]
            assert data["domain_spec"]["focus"]["id"] == 1
            assert "GOLD_SENTINEL" not in str(data)
            ev = [{"source_id": "1:0:0", "quote": "Player"}]
            field = {
                "id": "personNation",
                "domain": "Person",
                "label": "Nationality",
                "description": "Nationality",
                "datatype": "string",
                "semantic_role": "nationality",
                "evidence": [{"source_id": "1:bio", "quote": "French"}],
            }
            patch = {
                "classes_upsert": [
                    {"id": "Person", "label": "Person", "description": "A person", "evidence": ev}
                ],
                "data_properties_upsert": [field],
                "rationale": "Identify people",
            }
            return (
                json.dumps(
                    {
                        "schema_patch": patch,
                        "coverage": [
                            {"requirement_id": "n1", "status": "unsupported", "reason": "Not modeled yet"},
                            {
                                "requirement_id": "n2",
                                "status": "covered",
                                "schema_ids": ["personNation"],
                                "realization": "predicate_path",
                                "reason": "Player nationality",
                            },
                        ],
                    }
                ),
                {},
                "stop",
            )

    def evaluate(*args, **kwargs):
        schema = args[5]
        graph = {
            "entities": [{"id": "p", "class_id": "Person", "evidence": []}],
            "object_facts": [],
            "data_facts": [
                {
                    "id": "d",
                    "subject": "p",
                    "predicate": "personNation",
                    "value": "French",
                    "evidence": [{"source_id": "1:bio", "quote": "Person A was French."}],
                }
            ],
            "graph_quality": {"passed": True, "issues": []},
        }
        return {
            "schema": schema,
            "graph": graph,
            "functions": [],
            "tests": [],
            "trace": {"events": []},
            "metrics": {"em": 0.0, "f1": 0.0},
        }

    q = {"context_id": "1", "id": "1", "question": "What nationality for 17 goals?"}
    monkeypatch.setattr(
        driver, "load_inputs", lambda: ({"1": example(1)}, [q], {"1": "GOLD_SENTINEL"}, None)
    )
    monkeypatch.setattr(driver, "model_roles", lambda: {"judge": {"model": "fake"}})
    monkeypatch.setattr(driver, "role_environment", lambda _: {})
    monkeypatch.setattr(driver, "sha", lambda _: "fingerprint")
    monkeypatch.setattr(driver, "ModelClient", Client)
    monkeypatch.setattr(driver, "schema_logic", lambda *_: True)
    monkeypatch.setattr(driver, "export_schema", lambda *_: None)
    monkeypatch.setattr(driver, "export_graph", lambda *_: None)
    monkeypatch.setattr(driver, "evaluate", evaluate)
    monkeypatch.setattr(driver, "review_ontology", lambda *_: {"issues": [], "suggestions": []})

    def run():
        driver.train(tmp_path, [1], requirements_batch_size=1, observe_impact=False)

    run()
    assert calls == ["Domain", "Intent", "LocalRequirements", "BoundDraft"]
    folder = tmp_path / "questions/001"
    audit = domain.read(folder / "competency_audit.json")
    assert audit["path_counts"] == {"exact_anchor": 1}
    assert audit["bindings"]["selector_needs"][0]["coverage"] == "unsupported"
    run()
    assert len(calls) == 4
    with pytest.raises(ValueError, match="Changed protocol"):
        driver.train(
            tmp_path, [1], requirements_batch_size=2, observe_impact=False, allow_engineering_update=True
        )
    s.save(folder / "requirements.json", {})
    with pytest.raises(ValueError, match="requirements changed"):
        run()


def test_supplement_requires_a_reciprocal_link_and_preserves_need(tmp_path):
    source = example(1)
    source["table"]["cells"][2]["links"] = ["person"]
    view, _, refs = domain.reference_view(domain_sample(source), source, [])
    req = {
        "task_scope": "What nationality for the scorer?",
        "competency": local()["competency"],
        "needs": [{"id": "n2", "description": "Nationality", "evidence": [refs["R1C0"]]}],
    }
    original = deepcopy(req)
    client = Fake()

    def choose(_, payload):
        assert payload["needs"][0]["allowed_sentence_ids"] == ["P0S0", "P0S1"]
        return json.dumps({"supported": [{"need_id": "n2", "sentence_id": "P0S1"}]}), {}, "stop"

    client.complete = choose
    result = domain.supplement(client, tmp_path, source, req, view, refs)
    assert result["suggested_evidence"] == [
        {"need_id": "n2", "linked_cells": ["1:1:0"], "evidence": refs["P0S1"]}
    ]
    assert req == original
    source["paragraphs"][0]["linked_cells"] = []
    assert domain.review_inputs(source, req, view) == ({}, {"n2": "no_direct_link"})


def test_reject_unrelated_support_sentence(tmp_path):
    source = example(1)
    source["table"]["cells"][2]["links"] = ["person"]
    view, _, refs = domain.reference_view(domain_sample(source), source, [])
    req = {
        "task_scope": "What nationality for the scorer?",
        "competency": local()["competency"],
        "needs": [{"id": "n2", "description": "Nationality", "evidence": [refs["R1C0"]]}],
    }
    client = Fake()
    client.complete = lambda *_: (
        json.dumps({"supported": [{"need_id": "n2", "sentence_id": "P99S0"}]}),
        {},
        "stop",
    )
    result = domain.supplement(client, tmp_path, source, req, view, refs)
    assert result["rejected"] and not result["suggested_evidence"]


def test_multi_link_review_separates_predicates_and_ignores_inferred_edges():
    source = example(1)
    source["table"]["cells"][2]["links"] = ["a", "a", "b"]
    fact = {"id": "f", "predicate": "scorer", "object": "a", "evidence": [{"source_id": "1:1:0"}]}
    graph = {
        "object_facts": [
            fact,
            dict(fact, id="g", predicate="team", object="b"),
            dict(fact, id="Axiom_1", object="b"),
        ]
    }
    [check] = domain.multi_link_review(source, graph)
    assert check["review_needed"] and check["distinct_pages"] == 2
    assert check["targets_by_predicate"] == {"scorer": 1, "team": 1}
    graph["object_facts"].append(dict(fact, id="h", object="b"))
    assert not domain.multi_link_review(source, graph)[0]["review_needed"]


def test_original_modifiers_survive_even_if_model_omits_country():
    source = example(1)
    question = "Which U.S.A. team signed the ten-season scorer of 17 goals?"
    _, _, refs = domain.reference_view(domain_sample(source), source, [])
    result = domain.validate_local(local(), lambda x: x, question, intent(), refs)
    assert result["competency"]["unmapped_modifiers"] == ["U.S.A.", "ten-season"]


def test_person_match_requires_literal_conditions_in_the_same_sentence():
    source = example(1)
    source["table"]["cells"][2]["links"] = ["person"]
    source["paragraphs"][0]["text"] = (
        "He played football. He joined Rangers. A ten-season association with Rangers followed."
    )
    view, _, _ = domain.reference_view(domain_sample(source), source, [])
    question = "Who had a ten-season association with Rangers?"
    req = {
        "task_scope": question,
        "query_slots": [{"kind": "string", "query_quote": "Rangers"}],
        "competency": dict(local()["competency"], explicit_modifiers=domain.modifiers(question)),
        "needs": [
            {"id": "n2", "description": question, "evidence": [{"source_id": "1:1:0", "quote": "Name1"}]}
        ],
    }
    choices, alerts = domain.review_inputs(source, req, view)
    assert list(choices["n2"]) == ["P0S2"] and alerts == {}
    view["paragraphs"].pop()
    assert domain.review_inputs(source, req, view) == (
        {},
        {"n2": "no_linked_sentence_with_literal_conditions"},
    )


def test_reopen_selector_only_for_unique_same_column_subject():
    source = example(1)
    cells = source["table"]["cells"]
    cells[2]["links"] = ["person"]
    question = "Who had a ten-season association with Rangers?"
    req = {
        "task_scope": question,
        "query_slots": [{"kind": "string", "query_quote": "Rangers"}],
        "competency": dict(local()["competency"], explicit_modifiers=domain.modifiers(question)),
        "needs": [{"id": "n1", "description": question, "evidence": [{"source_id": "1:1:0"}]}],
    }

    def add_subject(sid, wiki):
        source["paragraphs"].append(
            dict(
                source["paragraphs"][0],
                id=wiki,
                source_uid=wiki,
                wiki_id=wiki,
                linked_cells=[sid],
                text="A ten-season association with Rangers.",
            )
        )

    def review():
        view, _, _ = domain.reference_view(domain_sample(source), source, [])
        return domain.review_inputs(source, req, view)

    add_subject("1:1:1", "outside_column")
    cells[3]["links"] = ["outside_column"]
    assert not review()[0]
    add_subject("1:2:0", "alternative")
    cells[4]["links"] = ["alternative"]
    choices, alerts = review()
    assert alerts == {"n1": "alternative_subject_check_original_row"}
    assert next(iter(choices["n1"].values()))["cell_ids"] == ["1:2:0"]
    cells.append(dict(cells[4], id="1:3:0", row=3, links=["another"]))
    add_subject("1:3:0", "another")
    assert review() == ({}, {"n1": "ambiguous_alternative_subject"})
