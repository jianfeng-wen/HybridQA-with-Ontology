"""Schema IDs are semantic tool arguments, never verbatim query literals."""
import json
from copy import deepcopy

import pytest
from test_ontology_evaluation_v6 import fixture

from fibo_hybridqa import paper_function_agent_v6 as agent
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_calls_v6 import extract_arguments
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.schema_arguments_v6 import validate_value


def function():
    return s.FunctionDef.model_validate({
        'id': 'readRequestedField', 'label': 'Read requested field',
        'description': 'Read the requested team attribute from observed teams.',
        'evidence': [{'source_id': 'text', 'quote': 'Teams'}],
        'parameters': [{'name': 'field', 'kind': 'schema_element', 'description': 'Requested team property',
                        'slot': {'type': 'string', 'description': 'Requested property'}}],
        'steps': [{'id': 'teams', 'operator': 'lookup_entities', 'arguments': {'entity_types': ['Team']}},
                  {'id': 'values', 'operator': 'column_values',
                   'arguments': {'items': {'$step': 'teams', 'path': ['entities']}, 'field': {'$param': 'field'}}}],
        'output_step': 'values', 'output_kind': 'list', 'schema_dependencies': ['Team', 'region']}).model_dump()


def test_agent_schema_id_does_not_enter_verbatim_slot_extraction(monkeypatch, tmp_path):
    schema, graph = fixture()
    graph['entities'] = graph['entities'][:1]
    before = deepcopy((schema, graph))
    def extract(_client, _query, fn, *_rest):
        assert fn['parameters'] == []
        return {}, {'slots': {}}
    monkeypatch.setattr(agent, 'extract_arguments', extract)
    args, receipt = agent.bind_arguments(None, 'Where are the teams based?', function(),
                                         schema, graph, tmp_path, {'field': 'region'}, {})
    assert args == {'field': 'region'}
    assert receipt['schema_bindings'][0]['source'] == 'agent_schema'
    assert receipt['schema_bindings'][0]['schema_sha256'] == s.digest(schema)
    result = run_function(function(), args, schema, graph)
    assert 'Southern Europe' in result['value']
    assert result['trace'] and 'd' in result['fact_ids']
    assert (schema, graph) == before


@pytest.mark.parametrize('value', ['madeUpProperty', 'where', ['region'], {'id': 'region'}])
def test_invalid_schema_arguments_are_rejected_before_extraction(value, tmp_path):
    schema, graph = fixture()
    with pytest.raises(ValueError, match='SCHEMA_ARGUMENT'):
        agent.bind_arguments(None, 'Where are the teams based?', function(), schema, graph,
                             tmp_path, {'field': value}, {})


def test_declared_schema_enum_is_enforced():
    schema, _ = fixture()
    p = function()['parameters'][0]
    p['slot']['enum'] = ['region']
    with pytest.raises(ValueError, match='outside parameter enum'):
        validate_value(p, 'Team', schema, source='agent_schema')


class Client:
    protocol = 'openai'

    def __init__(self, value='region', evidence='Where', extra=False):
        self.env = {'OPENAI_MODEL': 'offline', 'OPENAI_BASE_URL': 'https://invalid.test'}
        self.value, self.evidence, self.extra, self.requests = value, evidence, extra, []

    def complete(self, prompt, payload):
        self.requests.append(payload)
        bindings = {'field': {'value': self.value, 'evidence': self.evidence,
                              'reason': 'The question requests the geographical region of teams.'}}
        if self.extra:
            bindings['invented'] = bindings['field']
        return json.dumps({'bindings': bindings}), {}, 'stop'


def test_omitted_schema_parameter_uses_schema_aware_binding(tmp_path):
    schema, graph = fixture()
    client = Client()
    args, receipt = extract_arguments(client, 'Where are the teams based?', function(), schema, graph, tmp_path)
    assert args == {'field': 'region'}
    assert len(client.requests) == 1
    payload = client.requests[0]
    assert payload['schema']['data_properties'][0]['id'] == 'region'
    assert payload['candidates']['field'] == ['Team', 'region']
    assert 'graph' not in payload and 'gold' not in payload
    assert receipt['schema_bindings'][0]['query_evidence'] == 'Where'
    assert receipt['schema_bindings'][0]['request_key']


@pytest.mark.parametrize('client', [Client('unknown'), Client(evidence='not in question'),
                                   Client(None), Client(extra=True)])
def test_invalid_fallback_binding_is_not_executed(client, tmp_path):
    schema, graph = fixture()
    with pytest.raises(ValueError):
        extract_arguments(client, 'Where are the teams based?', function(), schema, graph, tmp_path)


def test_literal_suggestions_still_require_query_grounding(monkeypatch, tmp_path):
    schema, graph = fixture()
    fn = function()
    fn['parameters'].append({'name': 'count', 'kind': 'number', 'required': True,
                             'slot': {'type': 'number', 'description': 'Count'}})
    monkeypatch.setattr(agent, 'extract_arguments', lambda *_: (
        {'count': 3}, {'slots': {'count': {'value': 3, 'evidence': 'three'}}}))
    with pytest.raises(ValueError, match='ARGUMENT_SOURCE'):
        agent.bind_arguments(None, 'three teams', fn, schema, graph, tmp_path,
                             {'field': 'region', 'count': 999}, {})


def test_schema_value_from_observed_result_is_also_checked(tmp_path):
    schema, graph = fixture()
    with pytest.raises(ValueError, match='SCHEMA_ARGUMENT'):
        agent.bind_arguments(None, 'Where?', function(), schema, graph, tmp_path,
            {'field': {'$result': 'r1'}}, {'r1': {'value': 'madeUpProperty', 'fact_ids': ['d']}})


def test_agent_trajectory_contains_binding_operator_output_and_final_answer(tmp_path):
    schema, graph = fixture()
    graph['entities'] = graph['entities'][:1]
    class ToolClient(Client):
        def complete(self, prompt, payload):
            self.requests.append(payload)
            if not payload['results']:
                value = {'action': 'call_function', 'function_id': 'readRequestedField',
                         'arguments': {'field': 'region'}}
            else:
                value = {'action': 'finish', 'result_id': 'result1'}
            return json.dumps(value), {}, 'stop'
    result = agent.run_agent(ToolClient(), 'Use F with typed arguments from S.',
                            'Where are the teams based?', schema, graph, tmp_path, functions=[function()])
    assert result['abstained'] is False
    assert result['answer']['value'] == ['Southern Europe']
    observation = result['events'][0]['observation']
    assert observation['value'] == ['Southern Europe']
    assert observation['trace'] and observation['fact_ids']
    assert observation['parameter_extraction']['schema_bindings'][0]['value'] == 'region'
    assert result['events'][1]['action']['action'] == 'finish'


@pytest.mark.parametrize('bad_value', ['$ 2.5m', '2.5', True, {'$slot': 'budget'}])
def test_catalog_action_rejects_untyped_query_numbers_before_execution(bad_value):
    schema, _ = fixture()
    fn = function()
    fn['parameters'] = [{'name': 'budget', 'kind': 'number', 'description': 'Budget',
                         'slot': {'type': 'number', 'description': 'Budget in question'}}]
    model = agent.catalog_action_model([fn], schema)
    with pytest.raises(ValueError):
        model.model_validate({'action': 'call_function', 'function_id': fn['id'],
                              'arguments': {'budget': bad_value}})
    assert model.model_validate({'action': 'call_function', 'function_id': fn['id'],
                                 'arguments': {'budget': 2.5}}).model_dump()['arguments'] == {'budget': 2.5}
    assert model.model_validate({'action': 'call_function', 'function_id': fn['id']}).model_dump()['arguments'] == {}


def test_catalog_call_shapes_are_bound_to_function_id_and_preserve_result_references():
    schema, _ = fixture()
    fn = function()
    other = deepcopy(fn)
    other['id'] = 'fromRecords'
    other['parameters'] = [{'name': 'records', 'kind': 'entity_records', 'description': 'Observed records'}]
    model = agent.catalog_action_model([fn, other], schema)
    reference = {'$result': 'result1', 'path': [0, 'name']}
    value = model.model_validate({'action': 'call_function', 'function_id': 'fromRecords',
                                  'arguments': {'records': reference}}).model_dump()
    assert value['arguments'] == {'records': reference}
    for arguments in ({'field': 'region'}, {'records': []}, {}):
        with pytest.raises(ValueError):
            model.model_validate({'action': 'call_function', 'function_id': 'fromRecords', 'arguments': arguments})
    with pytest.raises(ValueError):
        model.model_validate({'action': 'call_function', 'function_id': 'absent', 'arguments': {}})


def test_catalog_schema_inputs_remain_optional_and_reject_unknown_schema_ids():
    schema, _ = fixture()
    fn = function()
    model = agent.catalog_action_model([fn], schema)
    assert model.model_validate({'action': 'call_function', 'function_id': fn['id']}).model_dump()['arguments'] == {}
    with pytest.raises(ValueError):
        model.model_validate({'action': 'call_function', 'function_id': fn['id'], 'arguments': {'field': 'invented'}})
