"""Shared temporal prompts and conservative, non-mutating structural validation."""
from copy import deepcopy
from pathlib import Path

import pytest

from fibo_hybridqa import batch_requirements_v6 as br
from fibo_hybridqa.function_composer_v6 import GUIDANCE
from fibo_hybridqa.temporal_profile_v6 import PROFILE, audit, guidance


def temporal(value='2017-02', precision='month', modifier='END'):
    roles = ['temporal_raw_text', 'temporal_normalized_value', 'temporal_precision', 'temporal_modifier']
    schema = {'data_properties': [{'id': role, 'semantic_role': role} for role in roles]}
    graph = {'data_facts': [{'id': str(i), 'subject': 't', 'predicate': role, 'value': v}
             for i, (role, v) in enumerate(zip(roles, ['late February 2017', value, precision, modifier], strict=True))]}
    return schema, graph


def test_formal_prompt_stages_receive_only_relevant_temporal_contracts(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    import run_batch_hybridqa_v6 as batch
    import run_hybridqa_function_v6 as legacy
    for stage, prompt in [('requirements', br.REQUIREMENTS), ('draft', br.DRAFT),
                          ('compose', GUIDANCE), ('build', legacy.prompts()['build']), ('repair', batch.REPAIR)]:
        assert guidance(stage) in prompt
        assert PROFILE not in prompt
    assert 'CURRENT S' in guidance('build')
    assert 'not automatically the time of every linked' in PROFILE
    assert 'temporal_profile' in legacy.inference_protocol()['prompts']


def test_month_and_modifier_are_preserved_without_creating_an_exact_day():
    schema, graph = temporal()
    before = deepcopy(graph)
    result = audit(schema, graph)
    assert result['passed'] and graph == before
    assert result['semantics_verified'] is False and result['source_coverage_verified'] is False
    assert result['fact_counts']['temporal_modifier'] == 1


@pytest.mark.parametrize('value,precision', [('2017', 'year'), ('2017-02', 'month'),
    ('2016-02-29', 'day'), ('2017-02-15T09:30:00Z', 'datetime')])
def test_supported_precision_values(value, precision):
    assert audit(*temporal(value, precision))['passed']


@pytest.mark.parametrize('value,precision', [('2017-02', 'day'), ('2017-02-30', 'day'),
    ('2017-13', 'month'), ('early February 2017', 'month'), ('PRESENT_REF', 'month')])
def test_invalid_or_unresolved_values_are_not_accepted_as_exact_calendar_values(value, precision):
    assert not audit(*temporal(value, precision))['passed']


def test_unresolved_raw_text_can_be_retained_without_a_normalized_value():
    schema, graph = temporal()
    graph['data_facts'] = graph['data_facts'][:1]
    assert audit(schema, graph)['passed']


def test_current_at_source_is_distinct_from_an_unqualified_current_flag():
    schema = {'data_properties': [{'id': 'state', 'semantic_role': 'temporal_status'}]}
    graph = {'data_facts': [{'id': 's', 'subject': 'usage', 'predicate': 'state', 'value': 'current_at_source'}]}
    assert audit(schema, graph)['passed']
    graph['data_facts'][0]['value'] = 'current'
    assert not audit(schema, graph)['passed']


def test_schema_quote_feedback_displays_original_without_rewriting_the_proposal():
    refs = {'T1_P0S0': {'source_id': 'p', 'quote': 'It followed an unusual agreement.'}}
    patch = {'classes_upsert': [{'id': 'Event', 'evidence': [
        {'source_id': 'T1_P0S0', 'quote': 'It followed a unusual agreement.'}]}]}
    patch['data_properties_upsert'] = [{'id': 'eventDescription', 'evidence': [
        {'source_id': 'T1_P0S0', 'quote': 'It followed a unusual agreement.'}]}]
    before = deepcopy(patch)
    with pytest.raises(ValueError, match='an unusual agreement') as error:
        br.expand_references(patch, refs)
    assert 'Event' in str(error.value) and 'eventDescription' in str(error.value)
    assert str(error.value).count('original_unit') == 1
    assert patch == before
