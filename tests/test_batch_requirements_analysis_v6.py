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


def blank_inputs(text=''):
    sources = {str(n): source(n) for n in (1, 2)}
    sources['1']['table']['cells'][-1]['raw_text'] = text
    questions = [{'context_id': str(n), 'question': 'Which country?'} for n in (1, 2)]
    return br.packet(sources, questions, [1, 2]), sources


@pytest.mark.parametrize('text', ['', ' \t'])
def test_visible_blank_cell_is_addressable_as_structure_without_fabricated_quote(text):
    (payload, refs, material), sources = blank_inputs(text)
    reference = refs['T1_R1C1']
    assert reference == {'kind': 'empty_cell', 'source_id': '1:1:1', 'context_id': '1',
                         'row': 1, 'column': 1, 'raw_text': text, 'column_headers': ['Country']}
    assert 'quote' not in reference and material['1:1:1'] == text
    for task in payload['tasks']:
        for group in ('column_header_rows', 'sample_rows'):
            for row in task['source'][group]:
                for cell in row['cells']:
                    assert cell['source_id'] in refs
    cell = payload['tasks'][0]['source']['sample_rows'][0]['cells'][1]
    assert cell['reference_kind'] == 'empty_cell' and cell['text'] == text
    value = requirements()
    value['needs'][0].update(basis='corpus', source_refs=['T1_R1C1', 'T2_R0C1'])
    need = br.validate(value, [1, 2], refs)['needs'][0]
    assert need['structural_evidence'] == [reference]
    assert need['evidence'] == [{'source_id': '2:0:1', 'quote': 'Country'}]
    assert sources['1']['table']['cells'][-1]['raw_text'] == text


def test_blank_structure_cannot_be_used_as_schema_or_instance_text_evidence():
    from fibo_hybridqa import sequential_schema_v4 as s
    (_, refs, material), _ = blank_inputs()
    for quote in ('', 'unknown', '0'):
        patch = {'classes_upsert': [{'id': 'Person', 'evidence':
                 [{'source_id': 'T1_R1C1', 'quote': quote}]}]}
        with pytest.raises(ValueError, match='STRUCTURAL_REFERENCE_ONLY'):
            br.expand_references(patch, refs)
        with pytest.raises(ValueError, match='exact original substring'):
            s.check_evidence([{'source_id': '1:1:1', 'quote': quote}], material)


@pytest.mark.parametrize('text', ['0', 'false', 'N/A'])
def test_explicit_literals_are_not_reclassified_as_empty_cells(text):
    (_, refs, _), _ = blank_inputs(text)
    assert refs['T1_R1C1'] == {'source_id': '1:1:1', 'quote': text}
    value = requirements()
    value['needs'][0].update(basis='corpus', source_refs=['T1_R1C1'])
    need = br.validate(value, [1, 2], refs)['needs'][0]
    assert need['evidence'][0]['quote'] == text and need['structural_evidence'] == []


def test_structure_support_does_not_accept_invented_or_duplicate_addresses():
    (_, refs, _), _ = blank_inputs()
    for aliases in (['T1_R999C1'], ['T1_R1C1', 'T1_R1C1']):
        value = requirements()
        value['needs'][0].update(basis='corpus', source_refs=aliases)
        with pytest.raises(ValueError):
            br.validate(value, [1, 2], refs)
    value = requirements()
    value['needs'][0]['structural_evidence'] = [{'kind': 'empty_cell', 'source_id': 'invented'}]
    with pytest.raises(ValueError, match='Extra inputs'):
        br.validate(value, [1, 2], refs)


def test_legacy_text_reference_interface_still_excludes_empty_quotes():
    from fibo_hybridqa.domain_requirements_v6 import reference_view
    from fibo_hybridqa.hybridqa_data import sampled_source
    _, sources = blank_inputs()
    _, _, refs = reference_view(sampled_source(sources['1'], sample_count=10), sources['1'], [])
    assert 'R1C1' not in refs and all(r['quote'].strip() for r in refs.values())
