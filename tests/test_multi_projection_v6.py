"""Multi-field projection: row-aligned intermediate records, never a flattened list."""
from pathlib import Path

import pytest

from fibo_hybridqa import paper_function_agent_v6 as agent
from fibo_hybridqa.operator_contracts import ContractError
from fibo_hybridqa.oak_runtime_v6 import record_view, run_function


def world():
    schema = {'classes': [{'id': 'Town', 'parents': []}, {'id': 'Country', 'parents': []}],
              'object_properties': [{'id': 'townCountry', 'domain': 'Town', 'range': 'Country',
                                     'inverse_properties': []}],
              'data_properties': [
                  {'id': 'townName', 'domain': 'Town', 'datatype': 'string', 'label': 'name'},
                  {'id': 'townProvince', 'domain': 'Town', 'datatype': 'string', 'label': 'province'},
                  {'id': 'townPopulation', 'domain': 'Town', 'datatype': 'integer',
                   'label': 'population', 'numeric_role': 'quantity'}],
              'constraints': [], 'axioms': [], 'equivalences': []}
    quote = [{'source_id': 'p1', 'quote': 'Kapan'}]
    graph = {
        'entities': [{'id': 't1', 'class_id': 'Town', 'label': 'Kapan'},
                     {'id': 't2', 'class_id': 'Town', 'label': 'Goris'},
                     {'id': 'c1', 'class_id': 'Country', 'label': 'Armenia'}],
        'object_facts': [{'id': 'o1', 'subject': 't1', 'predicate': 'townCountry', 'object': 'c1'}],
        'data_facts': [
            {'id': 'd1', 'subject': 't1', 'predicate': 'townName', 'value': 'Kapan', 'evidence': quote},
            {'id': 'd2', 'subject': 't1', 'predicate': 'townProvince', 'value': 'Syunik',
             'evidence': [{'source_id': 'p1', 'quote': 'Syunik Province'}]},
            {'id': 'd3', 'subject': 't1', 'predicate': 'townPopulation', 'value': '42000',
             'unit': {'kind': 'count', 'unit': 'people', 'multiplier': '1',
                      'evidence': [{'source_id': 'p1', 'quote': '42,000 people'}]},
             'evidence': [{'source_id': 'p1', 'quote': '42,000 people'}]},
            {'id': 'd4', 'subject': 't2', 'predicate': 'townName', 'value': 'Goris',
             'evidence': [{'source_id': 'p2', 'quote': 'Goris'}]},
            {'id': 'd5', 'subject': 't2', 'predicate': 'townProvince', 'value': 'Syunik',
             'evidence': [{'source_id': 'p2', 'quote': 'Syunik Province'}]}]}
    return schema, graph


def projection(fields, kind='records'):
    return agent.ProgramAction(action='run_program', output_kind=kind, steps=[
        dict(id='a', operator='lookup_entities', arguments={'entity_types': ['Town']}),
        dict(id='b', operator='project_properties', arguments={
            'entities': {'$step': 'a', 'path': ['entities']}, 'property_names': fields})])


def test_multi_field_projection_keeps_rows_and_identity():
    schema, graph = world()
    fn = agent.temporary_program(projection(['townName', 'townProvince']), schema)
    assert fn['output_kind'] == 'records' and fn['answer_ready'] is False
    assert fn['steps'][-1]['operator'] == 'project_properties'
    result = run_function(fn, {}, schema, graph)
    rows = sorted(result['value'], key=lambda row: row['id'])
    assert [row['id'] for row in rows] == ['t1', 't2']
    assert rows[0]['type'] == 'Town' and rows[0]['_support_ids']
    # Values stay in their own row; columns are never concatenated.
    assert rows[0]['properties'] == {'townName': 'Kapan', 'townProvince': 'Syunik'}
    assert rows[1]['properties'] == {'townName': 'Goris', 'townProvince': 'Syunik'}
    assert result['fact_ids']
    assert [a['code'] for a in result['output_adaptations']] == ['projection_rows_kept']


@pytest.mark.parametrize('kind', ['list', 'records'])
def test_single_field_projection_keeps_scalar_list(kind):
    schema, graph = world()
    fn = agent.temporary_program(projection(['townName'], kind), schema)
    assert fn['output_kind'] == 'list' and fn['answer_ready'] is True
    assert [s['operator'] for s in fn['steps']][-2:] == ['project_properties', 'column_values']
    result = run_function(fn, {}, schema, graph)
    assert result['kind'] == 'list'
    assert sorted(result['value']) == ['Goris', 'Kapan']


def test_projected_records_feed_a_later_scalar_list(monkeypatch):
    schema, graph = world()
    first = agent.temporary_program(projection(['townName', 'townPopulation']), schema)
    observed = run_function(first, {}, schema, graph)
    second = agent.ProgramAction(action='run_program', output_kind='list',
        parameters=[dict(name='rows', kind='entity_records', class_id='Town',
                         description='observed towns')],
        arguments={'rows': {'$result': 'result1'}},
        steps=[dict(id='v', operator='column_values',
                    arguments={'items': {'$param': 'rows'}, 'field': 'townName'})])
    monkeypatch.setattr(agent, 'extract_arguments', lambda *args: ({}, {}))
    fn = agent.temporary_program(second, schema)
    args, binding = agent.bind_arguments(None, '', fn, schema, graph, Path('.'), second.arguments,
                                        {'result1': observed})
    assert [row['properties']['townName'] for row in args['rows']] == ['Kapan', 'Goris']
    assert binding['result_bindings'] == [
        {'parameter': 'rows', 'source_result_id': 'result1', 'path': []}]
    result = run_function(fn, args, schema, graph)
    assert result['kind'] == 'list' and sorted(result['value']) == ['Goris', 'Kapan']
    assert result['fact_ids']


def test_finish_needs_an_explicit_observed_value_for_records(monkeypatch, tmp_path):
    schema, graph = world()
    replies = iter([
        dict(projection(['townName', 'townProvince']).model_dump()),
        dict(action='finish', result_id='result1'),
        dict(action='finish', result_id='result1',
             answer={'kind': 'list', 'value': ['Kapan', 'Goris']})])
    monkeypatch.setattr(agent.s, 'invoke', lambda *args: (next(replies), 'key'))
    monkeypatch.setattr(agent, 'schema_view', lambda value: value)
    trace = agent.run_agent(None, '', 'Which towns?', schema, graph, tmp_path,
                            functions=[], mode='operators')
    errors = [e['observation'].get('error') for e in trace['events']
              if isinstance(e.get('observation'), dict) and 'error' in e['observation']]
    assert any('HELPER_ONLY' in (error or '') for error in errors)
    assert trace['answer']['value'] == ['Kapan', 'Goris']
    assert trace['support']


def test_answer_candidates_exclude_record_bookkeeping():
    schema, graph = world()
    fn = agent.temporary_program(projection(['townName']), schema)
    record = {'id': 't1', 'type': 'Town', 'primary_key': {}, '_support_ids': ['entity:t1'],
              'properties': {'townName': 'Kapan'}}
    observations = [{'value': [record]}]
    agent.grounded_answer({'kind': 'text', 'value': 'Kapan'}, observations)
    for fabricated in ('t1', 'entity:t1', 'Town'):
        with pytest.raises(ContractError):
            agent.grounded_answer({'kind': 'text', 'value': fabricated}, observations)


def test_record_view_rejects_unobserved_identity():
    schema, graph = world()
    entities = {row['id']: row for row in graph['entities']}
    with pytest.raises(ValueError):
        record_view([{'id': 'ghost', 'type': 'Town', 'townName': 'X'}], entities)
    with pytest.raises(ValueError):
        record_view([{'id': 't1', 'type': 'Country', 'townName': 'X'}], entities)
    with pytest.raises(ValueError):
        record_view({'entities': 'not-a-list'}, entities)


def test_projection_needs_schema_property_names():
    for fields in ([], 'townName', [3]):
        with pytest.raises(ValueError):
            agent.temporary_program(projection(fields), {})
