"""Analyze(T, Dt) specifies conceptual needs without fabricating fact citations."""
from copy import deepcopy

import pytest
from test_batch_pipeline_v6 import source

from fibo_hybridqa import batch_requirements_v6 as br


def requirements():
    return {
        'purpose': 'Answer table and linked-text questions', 'scope': 'People and places',
        'glossary': ['person', 'country'], 'modeling_distinctions': ['People are distinct from countries.'],
        'needs': [{'id': 'N1', 'kind': 'attribute', 'description': 'Represent the requested nationality.',
                   'required': True, 'tasks': [1, 2], 'basis': 'task', 'source_refs': []}],
        'competencies': [{'task': n, 'needs': ['N1'], 'question_pattern': 'Which country?',
                          'answer_kind': 'text', 'limitations': []} for n in (1, 2)],
        'limitations': [],
    }


def inputs():
    return br.packet({str(n): source(n) for n in (1, 2)},
                     [{'context_id': str(n), 'question': 'Which country?', 'gold': 'SECRET'}
                      for n in (1, 2)], [1, 2], 'A custom domain task T')


def test_task_driven_requirement_does_not_need_an_instance_fact_quote():
    payload, refs, _ = inputs()
    assert payload['task_description'] == 'A custom domain task T'
    assert 'SECRET' not in str(payload)
    value = requirements()
    original = deepcopy(value)
    checked = br.validate(value, [1, 2], refs)
    assert checked['needs'][0]['evidence'] == []
    assert checked['needs'][0]['basis'] == 'task'
    assert value == original


def test_world_knowledge_remains_an_explicit_modeling_hypothesis():
    _, refs, _ = inputs()
    value = requirements()
    value['needs'][0].update(basis='modeling_hypothesis', kind='constraint',
        description='Consider contextual identity for people with equal names.', required=False)
    need = br.validate(value, [1, 2], refs)['needs'][0]
    assert need['evidence'] == [] and need['basis'] == 'modeling_hypothesis'
    assert not need['required']


def test_corpus_requirement_restores_quote_and_owner_from_one_immutable_reference():
    _, refs, _ = inputs()
    value = requirements()
    # A shared conceptual need can apply to multiple tasks; its anchor has one owner.
    value['needs'][0].update(basis='corpus', source_refs=['T2_R0C1'])
    need = br.validate(value, [1, 2], refs)['needs'][0]
    assert need['tasks'] == [1, 2]
    assert need['evidence'] == [{'source_id': '2:0:1', 'quote': 'Country'}]
    assert refs['T2_R0C1']['source_id'] == '2:0:1'


def test_independent_requirement_errors_are_reported_together():
    _, refs, _ = inputs()
    value = requirements()
    value['needs'][0].update(basis='corpus', source_refs=['invented-reference'])
    value['needs'].append({**value['needs'][0], 'id': 'N2', 'source_refs': []})
    value['competencies'][0]['needs'].append('N404')
    with pytest.raises(ValueError) as exc:
        br.validate(value, [1, 2], refs)
    message = str(exc.value)
    assert 'N1' in message and 'unknown source_refs' in message
    assert 'N2' in message and 'requires source_refs' in message
    assert 'Task 1' in message and 'valid global need IDs' in message


@pytest.mark.parametrize('patch', [
    {'source_refs': ['T99_R0C1']},
    {'source_refs': ['T1_R0C1', 'T1_R0C1']},
    {'evidence': [{'task': 1, 'quote': 'Fabricated copied quote'}]},
    {'tasks': [99]},
])
def test_invalid_references_and_free_text_citation_pairs_are_not_accepted(patch):
    _, refs, _ = inputs()
    value = requirements()
    value['needs'][0].update(patch)
    with pytest.raises(ValueError):
        br.validate(value, [1, 2], refs)


def test_schema_drafting_still_rejects_wrong_quote_for_a_valid_source_ref():
    _, refs, _ = inputs()
    patch = {'classes_upsert': [{'id': 'Person', 'evidence':
             [{'source_id': 'T1_R0C0', 'quote': 'Country'}]}]}
    with pytest.raises(ValueError, match='Quote must belong'):
        br.expand_references(patch, refs)
