import json
from copy import deepcopy

import pytest

from fibo_hybridqa import batch_graph_v6 as bg
from fibo_hybridqa import batch_requirements_v6 as br
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s


def source(n):
    cells = [
        {"id": f"{n}:{r}:{j}", "row": r, "column": j, "raw_text": v, "links": []}
        for r, row in enumerate([["Person", "Country"], ["Alice", "France"]])
        for j, v in enumerate(row)
    ]
    return {
        "split": "train",
        "context_id": str(n),
        "table": {"cells": cells, "header_rows": [0], "title": "People", "url": "url" + str(n)},
        "paragraphs": [],
    }


def schema(key=True):
    ev = [{"source_id": "1:0:0", "quote": "Person"}]

    def e(pid, **kw):
        return dict(id=pid, label=pid, description=pid, evidence=ev, **kw)

    return policy.Schema.model_validate(
        {
            "classes": [e("Person", primary_key=[["name"]] if key else [])],
            "data_properties": [
                e("name", domain="Person", datatype="string", semantic_role="identity_name"),
                e("country", domain="Person", datatype="string", semantic_role="country"),
            ],
        }
    ).model_dump()


def graph(n, country="France"):
    return {
        "entities": [
            {
                "id": f"e{n}",
                "label": "Alice",
                "class_id": "Person",
                "evidence": [{"source_id": f"{n}:1:0", "quote": "Alice"}],
            }
        ],
        "object_facts": [],
        "data_facts": [
            {
                "id": f"n{n}",
                "subject": f"e{n}",
                "predicate": "name",
                "value": "Alice",
                "evidence": [{"source_id": f"{n}:1:0", "quote": "Alice"}],
            },
            {
                "id": f"c{n}",
                "subject": f"e{n}",
                "predicate": "country",
                "value": country,
                "evidence": [{"source_id": f"{n}:1:1", "quote": country}],
            },
        ],
        "issues": [],
    }


def material():
    return {**s.source_material(source(1)), **s.source_material(source(2))}


def test_batch_merge_uses_keys_not_labels_and_preserves_evidence():
    originals = [graph(1), graph(2)]
    merged, audit = bg.merge(schema(), originals, material(), "batch")
    assert audit["before"] == 2 and audit["after"] == 1
    assert len(merged["data_facts"]) == 2
    assert all(len(f["evidence"]) == 2 for f in merged["data_facts"])
    assert originals[0]["entities"][0]["id"] == "e1"
    assert len(bg.merge(schema(False), originals, material(), "batch")[0]["entities"]) == 2
    partial = deepcopy(originals)
    partial[1]["data_facts"] = partial[1]["data_facts"][1:]
    assert len(bg.merge(schema(), partial, material(), "batch")[0]["entities"]) == 2
    with pytest.raises(ValueError, match="Duplicate source"):
        bg.merge(schema(), [graph(1), graph(1)], material(), "batch")


def test_merge_does_not_hide_conflicting_literals():
    mat = material()
    mat["2:1:1"] = "Italy"
    merged, _ = bg.merge(schema(), [graph(1), graph(2, "Italy")], mat, "batch")
    assert {f["value"] for f in merged["data_facts"] if f["predicate"] == "country"} == {"France", "Italy"}


def test_batch_merge_resolves_object_valued_key_components():
    sc = schema()
    sc["classes"].append({**sc["classes"][0], "id": "Record", "primary_key": [["owner"]]})
    sc["object_properties"] = [
        {
            "id": "owner",
            "domain": "Record",
            "range": "Person",
            "label": "owner",
            "description": "owner",
            "semantic_role": "owner",
            "evidence": [{"source_id": "1:0:0", "quote": "Person"}],
        }
    ]
    parts = [graph(1), graph(2)]
    for i, g in enumerate(parts, 1):
        g["entities"].append(
            {
                "id": f"r{i}",
                "label": "record",
                "class_id": "Record",
                "evidence": [{"source_id": f"{i}:0:0", "quote": "Person"}],
            }
        )
        g["object_facts"].append(
            {
                "id": f"o{i}",
                "subject": f"r{i}",
                "predicate": "owner",
                "object": f"e{i}",
                "evidence": [{"source_id": f"{i}:0:0", "quote": "Person"}],
            }
        )
    merged, audit = bg.merge(sc, parts, material(), "batch")
    assert audit["before"] == 4 and audit["after"] == 2
    assert len(merged["object_facts"]) == 1


@pytest.mark.parametrize("binding_passed", [True, False])
def test_chunk_scope_does_not_require_every_schema_concept(monkeypatch, tmp_path, binding_passed):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_batch_hybridqa_v6 as batch

    monkeypatch.setattr(
        batch.legacy, "build_graph", lambda c, p, src, sc, cache: (graph(int(src["context_id"])), "key", {})
    )
    monkeypatch.setattr(batch.legacy, "export_graph", lambda *a: None)

    def quality(folder, sc, g, *a):
        q = {"passed": True, "binding_passed": True}
        if "parts" in folder.parts:
            q = {
                "passed": False,
                "binding_passed": binding_passed,
                "issues": [{"code": "required_concept_path_empty"}],
            }
        g["graph_quality"] = q
        return q

    monkeypatch.setattr(batch.legacy, "apply_graph_quality", quality)
    _, q = batch.batch_build(None, schema(), {str(i): source(i) for i in (1, 2)}, tmp_path)
    assert q["passed"] is binding_passed
    if not binding_passed:
        assert q["source_binding_failures"] == [1, 2]


def test_one_global_requirements_document():
    sources = {str(i): source(i) for i in (1, 2)}
    questions = [{"context_id": str(i), "question": "Which country?", "answer": "SECRET"} for i in (1, 2)]
    payload, refs, _ = br.packet(sources, questions, [1, 2])
    assert "SECRET" not in str(payload)
    assert set(refs) >= {"T1_R0C0", "T2_R0C0"}
    needs = [
        {
            "id": "N",
            "kind": "attribute",
            "description": "Nationality",
            "required": True,
            "tasks": [1, 2],
            "basis": "corpus",
            "source_refs": ["T1_R0C1", "T2_R0C1"],
        }
    ]
    value = {
        "purpose": "QA",
        "scope": "People",
        "glossary": [],
        "modeling_distinctions": [],
        "needs": needs,
        "competencies": [
            {
                "task": i,
                "needs": ["N"],
                "question_pattern": "country",
                "answer_kind": "text",
                "limitations": [],
            }
            for i in (1, 2)
        ],
        "limitations": [],
    }
    req = br.validate(value, [1, 2], refs)
    assert len(req["needs"]) == 1 and len(req["needs"][0]["evidence"]) == 2
    value["needs"][0]["tasks"] = [1]
    with pytest.raises(ValueError, match=r"Task 2:.*need=N, declared tasks=\[1\]"):
        br.validate(value, [1, 2], refs)
    assert value["needs"][0]["tasks"] == [1]  # Feedback never silently changes applicability.
    value["needs"][0]["tasks"] = [1, 2]
    value["competencies"].reverse()
    with pytest.raises(ValueError, match="in order"):
        br.validate(value, [1, 2], refs)


def test_requirements_packet_keeps_all_rows_and_reference_contract():
    src = source(1)
    src["table"]["cells"].extend(
        {"id": f"1:{r}:0", "row": r, "column": 0, "raw_text": f"Name{r}", "links": []} for r in range(2, 45)
    )
    payload, refs, _ = br.packet({"1": src}, [{"context_id": "1", "question": "Who?"}], [1])
    assert payload["tasks"][0]["source"]["sampling"]["policy"] == "all_rows"
    assert "T1_R44C0" in refs
    model = br.contract(refs)
    assert model.model_json_schema()["title"] == "Requirements"
    item = model.model_fields["needs"].annotation.__args__[0]
    with pytest.raises(ValueError):
        item(id="N", kind="entity", description="name", tasks=[1], evidence=["T1_R44C0: Name44"])


def test_real_batch_requirements_and_schema_calls_share_the_batch(tmp_path):
    import json

    sources = {str(i): source(i) for i in (1, 2)}
    qs = [{"context_id": str(i), "question": "Which person?", "gold": "SECRET"} for i in (1, 2)]

    class Client:
        protocol = "test"

        def __init__(self):
            self.env = {"OPENAI_MODEL": "fake"}
            self.calls = []

        def complete(self, prompt, payload):
            self.calls.append(payload)
            assert "SECRET" not in str(payload)
            if payload["output_schema"]["title"] == "Requirements":
                value = {
                    "purpose": "QA",
                    "scope": "people",
                    "glossary": [],
                    "modeling_distinctions": [],
                    "needs": [
                        {
                            "id": "N",
                            "kind": "entity",
                            "description": "people",
                            "required": True,
                            "tasks": [1, 2],
                            "basis": "corpus",
                            "source_refs": ["T1_R0C0", "T2_R0C0"],
                        }
                    ],
                    "competencies": [
                        {
                            "task": i,
                            "needs": ["N"],
                            "question_pattern": "person",
                            "answer_kind": "text",
                            "limitations": [],
                        }
                        for i in (1, 2)
                    ],
                    "limitations": [],
                }
            elif payload["output_schema"]["title"] == "Keys":
                return (
                    json.dumps(
                        {
                            "keys": [
                                {"class_id": k, "candidates": [], "rationale": "Name alone is not a global key"}
                                for k in payload["menus"]
                            ]
                        }
                    ),
                    {},
                    "stop",
                )
            else:
                value = {
                    "schema_patch": {
                        "classes_upsert": [{**c, "primary_key": []} for c in schema()["classes"]],
                        "data_properties_upsert": schema()["data_properties"],
                        "rationale": "People",
                    },
                    'modeling_decisions': [{'class_id': 'Person', 'kind': 'entity', 'grain': 'One person',
                        'owned_properties': [p['id'] for p in schema()['data_properties']],
                        'temporal_roles': [], 'current_value_policy': 'intrinsic',
                        'key_candidates': [{'paths': [['name']], 'scope': 'source', 'reason': 'Local descriptor only'}]}],
                    "coverage": [
                        {
                            "requirement_id": "N",
                            "status": "covered",
                            "schema_ids": ["Person"],
                            "reason": "Typed",
                        }
                    ],
                }
            return json.dumps(value), {}, "stop"

    client = Client()
    sc, req, _, _, _ = br.draft(client, sources, qs, [1, 2], policy.Schema().model_dump(), {}, tmp_path, {})
    assert len(client.calls) == 3 and len(req["needs"]) == 1
    assert sc["classes"][0]["id"] == "Person"
    assert [x["task"] for x in client.calls[0]["tasks"]] == [1, 2]
    assert client.calls[0]['task_description'] == br.TASK_DESCRIPTION
    assert [x["task"] for x in client.calls[1]["batch"]["tasks"]] == [1, 2]


def test_schema_alias_expansion_requires_quote_from_that_unit():
    _, refs, _ = br.packet({"1": source(1)}, [{"context_id": "1", "question": "Who?"}], [1])
    patch = {
        "classes_upsert": [{"id": "Person", "evidence": [{"source_id": "T1_R0C0", "quote": "Person"}]}]
    }
    expanded = br.expand_references(patch, refs)
    assert expanded["classes_upsert"][0]["evidence"] == [{"source_id": "1:0:0", "quote": "Person"}]
    assert patch["classes_upsert"][0]["evidence"][0]["source_id"] == "T1_R0C0"
    patch["classes_upsert"][0]["evidence"][0]["quote"] = "Alice"
    with pytest.raises(ValueError, match="referenced source"):
        br.expand_references(patch, refs)


def test_key_selection_can_only_use_declared_paths_and_keeps_committed_keys():
    sc = schema(False)
    old = policy.Schema().model_dump()
    menus = br.key_menus(sc, old)
    assert menus["Person"]["K0"] == ["name"]
    choice = {"keys": [{"class_id": "Person", "candidates": ["K0"], "rationale": "Name candidate"}]}
    selected = br.apply_keys(choice, sc, menus, old, material())
    assert selected["classes"][0]["primary_key"] == [["name"]]
    assert sc["classes"][0]["primary_key"] == []
    choice["keys"][0]["candidates"] = ["season"]
    with pytest.raises(ValueError, match="candidate IDs"):
        br.apply_keys(choice, sc, menus, old, material())
    committed = schema()
    assert br.key_menus(committed, committed) == {}
    with pytest.raises(ValueError, match="every new class"):
        br.apply_keys(choice, committed, {}, committed, material())


def test_identity_design_requires_descriptors_and_rejects_name_only_global_keys():
    from fibo_hybridqa.requirements_v6 import check_modeling_design
    sc = schema(False)
    d = {'class_id': 'Person', 'kind': 'entity', 'grain': 'One person',
         'owned_properties': ['name', 'country'], 'temporal_roles': [], 'current_value_policy': 'intrinsic'}
    undescribed = deepcopy(sc)
    undescribed['data_properties'][0]['semantic_role'] = 'person_name'
    with pytest.raises(ValueError, match='label is not'):
        check_modeling_design(undescribed, [d])
    with pytest.raises(ValueError, match='scoped key candidates'):
        check_modeling_design(sc, [d])
    d['key_candidates'] = [{'paths': [['name']], 'scope': 'source', 'reason': 'Source-local descriptor'}]
    assert check_modeling_design(sc, [d])['identity_scope_reviewed']
    d['key_candidates'][0]['scope'] = 'global'
    with pytest.raises(ValueError, match='name or alias alone'):
        check_modeling_design(sc, [d])
    d['key_candidates'][0].update(paths=[['missing']])
    with pytest.raises(ValueError, match='unknown/incompatible'):
        check_modeling_design(sc, [d])


def test_identity_descriptor_list_is_absent_from_generated_contract_and_legacy_is_ignored():
    from fibo_hybridqa.requirements_v6 import ClassDesign, Draft, check_modeling_design
    assert 'identity_properties' not in ClassDesign.model_json_schema()['properties']
    assert 'identity_properties' not in Draft.model_json_schema()['$defs']['ClassDesign']['properties']
    design = {'class_id': 'Person', 'kind': 'entity', 'grain': 'One person',
        'owned_properties': ['name', 'country'], 'temporal_roles': [], 'current_value_policy': 'intrinsic',
        'key_candidates': [{'paths': [['name']], 'scope': 'source', 'reason': 'Local name'}]}
    legacy = {**deepcopy(design), 'identity_properties': ['country', 'missing', 'name', 'name']}
    result = check_modeling_design(schema(False), [legacy])
    assert result == check_modeling_design(schema(False), [design])
    assert result['identity_descriptor_source'] == 'schema.data_properties.semantic_role'
    assert 'identity_properties' not in result['decisions'][0]
    assert legacy['identity_properties'] == ['country', 'missing', 'name', 'name']
    with pytest.raises(ValueError, match='Extra inputs'):
        ClassDesign.model_validate({**design, 'unrelated_extra': []})


def test_legacy_identity_list_cannot_supply_missing_schema_identity_meaning():
    from fibo_hybridqa.requirements_v6 import check_modeling_design
    sc = schema(False)
    for p in sc['data_properties']:
        p['semantic_role'] = 'ordinary_attribute'
    design = {'class_id': 'Person', 'kind': 'entity', 'grain': 'One person',
        'owned_properties': ['name', 'country'], 'temporal_roles': [], 'current_value_policy': 'intrinsic',
        'identity_properties': ['name'],
        'key_candidates': [{'paths': [['name']], 'scope': 'source', 'reason': 'Local name'}]}
    with pytest.raises(ValueError, match='owned literal Schema property'):
        check_modeling_design(sc, [design])
    design['identity_limitation'] = 'No identity descriptor is evidenced in this fixture.'
    assert check_modeling_design(sc, [design])['passed']


@pytest.mark.parametrize('kind', ['association', 'event'])
def test_record_design_needs_no_artificial_identity_descriptor(kind):
    from fibo_hybridqa.requirements_v6 import check_modeling_design
    sc = schema(False)
    for p in sc['data_properties']:
        p['semantic_role'] = 'ordinary_attribute'
    design = {'class_id': 'Person', 'kind': kind, 'grain': 'One source assertion',
        'owned_properties': ['name', 'country'], 'temporal_roles': [], 'current_value_policy': 'not_applicable',
        'identity_properties': ['name', 'country']}
    report = check_modeling_design(sc, [design])
    assert report['passed'] and 'identity_properties' not in report['decisions'][0]
    assert all(p['semantic_role'] == 'ordinary_attribute' for p in sc['data_properties'])


def test_identity_descriptor_use_can_be_inherited_without_duplicate_design_list():
    from fibo_hybridqa.requirements_v6 import check_modeling_design
    sc = schema(False)
    sc['classes'].append({**deepcopy(sc['classes'][0]), 'id': 'SubPerson', 'parents': ['Person']})
    design = {'class_id': 'SubPerson', 'kind': 'entity', 'grain': 'One person subtype',
        'owned_properties': ['name', 'country'], 'temporal_roles': [], 'current_value_policy': 'intrinsic',
        'key_candidates': [{'paths': [['name']], 'scope': 'source', 'reason': 'Local inherited descriptor'}]}
    assert check_modeling_design(sc, [design])['passed']


def test_key_selection_cannot_promote_local_or_partial_compound_identity():
    from fibo_hybridqa.requirements_v6 import check_modeling_design
    sc = schema(False)
    for pid, role in [('registry', 'identity_descriptor'), ('code', 'identity_identifier')]:
        sc['data_properties'].append({**deepcopy(sc['data_properties'][0]), 'id': pid, 'semantic_role': role})
    sc = policy.check_schema(sc, material())
    design = [{'class_id': 'Person', 'kind': 'entity', 'grain': 'One registered person',
        'owned_properties': ['name', 'country', 'registry', 'code'], 'temporal_roles': [],
        'current_value_policy': 'intrinsic',
        'key_candidates': [{'paths': [['name']], 'scope': 'source', 'reason': 'Local name'},
                           {'paths': [['registry'], ['code']], 'scope': 'global', 'reason': 'Registry-qualified code'}]}]
    check_modeling_design(sc, design)
    old = policy.Schema().model_dump()
    menus = br.key_menus(sc, old, design)
    assert list(menus['Person'].values()) == [['registry'], ['code']]
    choice = {'keys': [{'class_id': 'Person', 'candidates': ['K0'], 'rationale': 'Incomplete'}]}
    with pytest.raises(ValueError, match='one complete global'):
        br.apply_keys(choice, sc, menus, old, material(), design)
    choice['keys'][0]['candidates'] = ['K0', 'K1']
    keyed = br.apply_keys(choice, sc, menus, old, material(), design)
    assert keyed['classes'][0]['primary_key'] == [['registry'], ['code']]
    local_only = deepcopy(design)
    local_only[0]['key_candidates'] = local_only[0]['key_candidates'][:1]
    assert br.key_menus(sc, old, local_only) == {'Person': {}}


def test_cross_source_merge_uses_business_identity_and_never_equal_labels_alone():
    sc = schema(False)
    sc['data_properties'].append({**deepcopy(sc['data_properties'][0]), 'id': 'code', 'semantic_role': 'identity_identifier'})
    sc['data_properties'].append({**deepcopy(sc['data_properties'][0]), 'id': 'issuer', 'semantic_role': 'identity_descriptor'})
    sc['classes'][0]['primary_key'] = [['issuer'], ['code']]
    mat = {**material(), 'a': 'RegistryA Alice code X17', 'b': 'RegistryA A. Example code X17',
           'c': 'RegistryA Alice code X18', 'd': 'RegistryB Alice code X17'}
    sc = policy.check_schema(sc, mat)
    graphs = []
    for sid, issuer, label, code in [('a', 'RegistryA', 'Alice', 'X17'), ('b', 'RegistryA', 'A. Example', 'X17'),
                                    ('c', 'RegistryA', 'Alice', 'X18'), ('d', 'RegistryB', 'Alice', 'X17')]:
        ev = [{'source_id': sid, 'quote': mat[sid]}]
        graphs.append({'entities': [{'id': sid, 'class_id': 'Person', 'label': label, 'evidence': ev}],
            'object_facts': [], 'issues': [], 'data_facts': [
                {'id': sid+pid, 'subject': sid, 'predicate': pid, 'value': value, 'evidence': ev}
                for pid, value in [('name', label), ('code', code), ('issuer', issuer)]]})
    merged, audit = bg.merge(sc, graphs, mat, 'identity-example')
    assert len(merged['entities']) == 3
    assert all(d['strategy'] == 'declared_complete_key' for d in audit['decisions'])
    sc['classes'][0]['primary_key'] = []
    unkeyed, audit = bg.merge(sc, graphs, mat, 'identity-unresolved')
    assert len(unkeyed['entities']) == 4
    assert all(d['strategy'] == 'source_local' for d in audit['decisions'])


def test_graph_quality_rejects_label_only_identity_and_reports_unresolved_merge_scope():
    from fibo_hybridqa.graph_quality_v6 import assess_graph_quality
    sc = schema(False)
    g = graph(1)
    g['data_facts'] = [f for f in g['data_facts'] if f['predicate'] != 'name']
    quality = assess_graph_quality(sc, g)
    assert not quality['passed'] and any(i['code'] == 'identity_attribute_missing' for i in quality['issues'])
    quality = assess_graph_quality(sc, graph(1))
    assert quality['passed'] and any(i['code'] == 'identity_merge_key_unresolved' for i in quality['issues'])


@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("incomplete", [False, True])
@pytest.mark.parametrize('adopt_kernel', [False, True])
def test_batch_controller_builds_every_corpus_before_one_function_proposal(monkeypatch, tmp_path, repair, incomplete, adopt_kernel):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_batch_hybridqa_v6 as batch

    sources = {str(i): source(i) for i in (1, 2)}
    questions = [{"id": str(i), "context_id": str(i), "question": "Which country?"} for i in (1, 2)]
    monkeypatch.setattr(batch, "load_inputs", lambda *a: (sources, questions, {}, None))
    monkeypatch.setattr(batch, "role_environment", lambda role: {"OPENAI_MODEL": "fake"})

    class Client:
        def __init__(self, *a):
            pass

        def close(self):
            pass

    monkeypatch.setattr(batch.legacy, "ModelClient", Client)
    if not adopt_kernel:
        monkeypatch.setattr(batch, 'transition', lambda *a: {'schema_status': 'rejected', 'blockers': ['graph_quality']})
    monkeypatch.setattr(
        batch.legacy, "analyze", lambda *a, **k: pytest.fail("No single-question requirements")
    )
    events = []
    req = {
        "needs": [
            {
                "id": "N",
                "kind": "entity",
                "required": True,
                "description": "people",
                "evidence": [{"source_id": "1:0:0", "quote": "Person"}],
            }
        ]
    }
    coverage = [{"requirement_id": "N", "status": "covered", "schema_ids": ["Person"], "reason": "People"}]

    def draft(*args):
        events.append(("R", list(args[3])))
        s.save(args[6] / "requirements.json", {"requirements": req})
        # New training seeds an immutable foundation before domain drafting.
        proposed = deepcopy(args[4])
        for kind, values in schema().items():
            proposed[kind].extend(values)
        return proposed, req, coverage, material(), material()

    monkeypatch.setattr(batch.br, "draft", draft)
    monkeypatch.setattr(batch.legacy, "schema_logic", lambda *a: True)
    monkeypatch.setattr(batch.legacy, "export_graph", lambda *a: None)

    def build(client, prompt, src, sc, cache):
        events.append(("G", src["context_id"]))
        return graph(int(src["context_id"])), "key", {}

    monkeypatch.setattr(batch.legacy, "build_graph", build)
    fn = {"id": "country", "parameters": [], "steps": []}
    seen_graphs = []

    def functions(client, sc, g, qs, indices, r, previous, mat, folder, feedback, **options):
        if seen_graphs:
            assert previous == ([fn] if adopt_kernel else [])
            assert options['candidate_functions'] == [fn]
        seen_graphs.append(s.digest(g))
        events.append(("F", len(g["entities"])))
        assert len(g["data_facts"]) == 2
        records = [
            {
                "task": i,
                "function_id": "country",
                "definition_sha256": s.digest(fn),
                "status": "passed",
                "arguments": {},
                "result": {"value": "France", "fact_ids": [g["data_facts"][0]["id"]]},
            }
            for i in indices
        ]
        if incomplete:
            s.save(folder / 'catalog_validation.json', {'blocking_tasks': [2]})
        return [fn], records

    monkeypatch.setattr(batch, "function_proposal", functions)

    def answer(client, sc, g, f, qs, indices, *args):
        events.append(("QA", tuple(indices), s.digest(g)))
        return [{"task": i, "question_id": str(i), "metrics": {"em": 1, "f1": 1}} for i in indices]

    monkeypatch.setattr(batch, "answer", answer)
    reviews = []

    def review(*a):
        reviews.append(1)
        issues = (
            [{"category": "function", "blocking": True, "description": "review once"}]
            if repair and len(reviews) == 1
            else []
        )
        return {"issues": issues, "schema_feedback": [], "function_feedback": [], "evidence_gaps": []}

    monkeypatch.setattr(batch, "review", review)
    if repair:

        def invoke(client, prompt, payload, model, validator, cache):
            return validator(
                model.model_validate(
                    {"schema_patch": {"rationale": "Retain"}, "coverage": coverage}
                ).model_dump()
            ), "repair"

        monkeypatch.setattr(batch.s, "invoke", invoke)

        def replay(sc, fn, probes):
            assert all(s.digest(p["graph"]) == seen_graphs[-1] for p in probes)
            return []

        monkeypatch.setattr(batch.legacy, "replay_probes", replay)
    budget = int(repair)
    result = batch.train(tmp_path, [1, 2], 2, budget)
    assert result["freeze_ready"] is (not incomplete and adopt_kernel) and result["completed"] == 2
    assert result['candidate_functions'] == 1
    assert [e[0] for e in events] == ["R"] + ["G", "G", "F", "QA"] * (2 if repair else 1)
    assert events[0][1] == [1, 2]
    assert (tmp_path / "batches/001/graph_adopted.json").exists() is adopt_kernel
    cp = json.loads((tmp_path/'batches/001/checkpoint.json').read_text(encoding='utf-8'))
    assert cp['candidate_functions'] == [fn]
    events.clear()
    batch.train(tmp_path, [1, 2], 2, budget)
    assert events == []
    changed_pool = deepcopy(cp)
    changed_pool['candidate_functions'][0]['id'] = 'changed'
    s.save(tmp_path/'batches/001/checkpoint.json', changed_pool)
    with pytest.raises(ValueError, match='Candidate function checkpoint artifact changed'):
        batch.train(tmp_path, [1, 2], 2, budget)
    s.save(tmp_path/'batches/001/checkpoint.json', cp)
    checkpoint = tmp_path / "batches/001/schema_adopted.json"
    s.save(checkpoint, {})
    with pytest.raises(ValueError, match="artifact changed"):
        batch.train(tmp_path, [1, 2], 2, budget)


def test_frozen_batch_has_one_graph_and_never_learns_requirements_or_functions(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_batch_hybridqa_v6 as batch

    training = tmp_path / "training"
    out = tmp_path / "frozen"
    s.save(training / "summary.json", {"mode": "batch_v6", "freeze_ready": True})
    s.save(training / "manifest.json", {"indices": [1, 2], "batch_size": 2})
    s.save(training / "schema_final.json", schema())
    s.save(training / "functions_final.json", [{"id": "f"}])
    sources = {str(i): source(i) for i in (1, 2)}
    qs = [{"id": str(i), "context_id": str(i), "question": "Who?"} for i in (1, 2)]
    monkeypatch.setattr(batch, "load_inputs", lambda split: (sources, qs, {"SECRET": "LABEL"}, None))
    monkeypatch.setattr(batch, "role_environment", lambda role: {"OPENAI_MODEL": "fake"})

    class Client:
        def __init__(self, *a):
            pass

        def close(self):
            pass

    monkeypatch.setattr(batch.legacy, "ModelClient", Client)
    monkeypatch.setattr(batch.br, "draft", lambda *a: pytest.fail("Frozen R forbidden"))
    monkeypatch.setattr(batch, "function_proposal", lambda *a: pytest.fail("Frozen F forbidden"))
    calls = []

    def build(client, sc, src, folder):
        assert len(src) == 2 and "SECRET" not in str(src)
        calls.append("G")
        return graph(1), {"passed": True}

    monkeypatch.setattr(batch, "batch_build", build)

    def answer(client, sc, g, fn, q, indices, *rest):
        calls.append("QA")
        assert indices == [1, 2] and fn == [{"id": "f"}]
        assert all(item["table_title"] == "People" for item in q)
        return [{"metrics": {"em": 1, "f1": 1}} for _ in indices]

    monkeypatch.setattr(batch, "answer", answer)
    assert batch.frozen(training, out, "train")["completed"] == 2
    assert calls == ["G", "QA"]
    assert s.digest(read_json(training / "schema_final.json")) == s.digest(schema())


def read_json(path):
    import json

    return json.loads(path.read_text(encoding="utf8"))
