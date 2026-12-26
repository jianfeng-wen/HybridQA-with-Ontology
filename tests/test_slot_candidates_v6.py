"""Regression tests for the empty-filter -> misleading Judge -> abort chain."""
import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import ClassVar

import pytest
from test_ontology_evaluation_v6 import diagnosis, fixture

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_calls_v6 import call_from_question, extract_arguments
from fibo_hybridqa.function_catalog_policy_v6 import exercise
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.ontology_evaluation_v6 import repair_targets, review, validate_review
from fibo_hybridqa.slot_candidates_v6 import constrain_slots


def function():
    return s.FunctionDef.model_validate({'id': 'regions', 'label': 'Regions',
        'description': 'Return matching regions', 'evidence': [{'source_id': 'text', 'quote': 'Teams'}],
        'parameters': [{'name': 'region', 'kind': 'string', 'description': 'Requested region',
                        'slot': {'type': 'string', 'description': 'Region'}}],
        'steps': [{'id': 'teams', 'operator': 'lookup_entities', 'arguments': {'entity_types': ['Team']}},
                  {'id': 'filtered', 'operator': 'filter_categorical', 'arguments': {
                      'entities': {'$step': 'teams'}, 'conditions': [{'field': 'region', 'values': [{'$param': 'region'}]}]}},
                  {'id': 'names', 'operator': 'column_values', 'arguments': {'items': {'$step': 'filtered'}, 'field': 'region'}}],
        'output_step': 'names', 'output_kind': 'list', 'answer_ready': True,
        'schema_dependencies': ['Team', 'region']}).model_dump()


class Client:
    env: ClassVar[dict] = {'OPENAI_MODEL': 'offline', 'OPENAI_BASE_URL': 'https://invalid.test', 'LLM_MAX_TOKENS': '2000'}
    protocol = 'openai'

    def __init__(self, value='Southern Europe', evidence='southern'):
        self.value, self.evidence, self.requests = value, evidence, []

    def complete(self, prompt, payload):
        self.requests.append(payload)
        return json.dumps({'slots': {'region': {'value': self.value, 'evidence': self.evidence,
                                                'basis': 'strongly_implied'}}}), {}, 'stop'


def test_field_scoped_enums_preserve_function_graph_and_query_evidence(tmp_path):
    schema, graph = fixture()
    schema['data_properties'].append({**schema['data_properties'][0], 'id': 'other'})
    graph['data_facts'].append({**graph['data_facts'][0], 'id': 'unrelated', 'predicate': 'other', 'value': 'Do not offer'})
    fn = function(); original = deepcopy((fn, graph))
    client = Client()
    value, proof = call_from_question(client, 'Find southern teams', fn, schema, graph, tmp_path)
    assert value['value'] == ['Southern Europe']
    spec = client.requests[0]['slot_specs']['region']
    assert spec['enum'] == ['Southern Europe']
    assert proof['slots']['region']['evidence'] == 'southern'
    assert proof['categorical_candidates'][0]['fields'] == ['region']
    assert (fn, graph) == original


@pytest.mark.parametrize('amount,word,multiplier', [(2.5, 'million', 1000000), (2500, 'thousand', 1000)])
def test_query_call_normalizes_money_before_numeric_filter(tmp_path, amount, word, multiplier):
    from test_grounding_patterns_v6 import fixture as money_fixture

    schema, graph = money_fixture()
    schema['data_properties'][1]['semantic_role'] = 'financial_price'
    for fact, value in zip(graph['data_facts'], ('2.4', '3')):
        fact['value'] = value
        fact['unit']['multiplier'] = '1000000'
    fn = function()
    fn.update(id='hotelsWithinBudget', schema_dependencies=['Hotel', 'price'])
    fn['parameters'] = [{'name': 'budget', 'kind': 'number', 'description': 'Maximum price',
                         'slot': {'type': 'number', 'description': 'Maximum price stated in the query'}}]
    fn['steps'] = [
        {'id': 'hotels', 'operator': 'lookup_entities', 'arguments': {'entity_types': ['Hotel']}},
        {'id': 'filtered', 'operator': 'filter_numeric', 'arguments': {
            'entities': {'$step': 'hotels'}, 'conditions': [{'field': 'price', 'maximum': {'$param': 'budget'}}]}},
        {'id': 'prices', 'operator': 'column_values', 'arguments': {'items': {'$step': 'filtered'}, 'field': 'price'}}]
    fn['output_step'] = 'prices'
    fn = s.FunctionDef.model_validate(fn).model_dump()
    quote = f'$ {amount} {word}'

    class MoneyClient(Client):
        def complete(self, prompt, payload):
            return json.dumps({'slots': {'budget': {'value': amount, 'evidence': quote,
                                                    'basis': 'explicit'}}}), {}, 'stop'

    result, receipt = call_from_question(MoneyClient(), f'Find hotels priced at most {quote}',
                                        fn, schema, graph, tmp_path)
    assert result['value'] == [2400000.0]
    assert receipt['slots']['budget']['evidence'] == quote
    assert float(receipt['normalizations'][0]['base_value']) == amount * multiplier
    assert receipt['normalizations'][0]['parser'] == 'quantulum3'


def test_unsupported_value_and_invented_evidence_are_rejected(tmp_path):
    schema, graph = fixture()
    for client in (Client('Unsupported'), Client(evidence='not in question')):
        with pytest.raises(ValueError, match='Runtime slot extraction failed'):
            extract_arguments(client, 'Find southern teams', function(), schema, graph, tmp_path/str(id(client)))


def test_large_vocab_is_explicitly_skipped_never_silently_truncated():
    schema, graph = fixture()
    graph['data_facts'] = [{**graph['data_facts'][0], 'id': str(i), 'value': str(i)} for i in range(33)]
    fn, receipts = constrain_slots(function(), schema, graph)
    assert fn['parameters'][0]['slot']['enum'] is None
    assert receipts[0]['candidate_count'] == 33
    assert receipts[0]['complete'] is False
    assert receipts[0]['status'] == 'vocabulary_too_large_unconstrained'


def test_declared_enum_conflict_does_not_widen_or_call_model(tmp_path):
    schema, graph = fixture(); fn = function()
    fn['parameters'][0]['slot']['enum'] = ['Northern Europe']
    client = Client()
    with pytest.raises(ValueError, match='SLOT_CANDIDATE_CONFLICT'):
        extract_arguments(client, 'Find southern teams', fn, schema, graph, tmp_path)
    assert client.requests == []


def test_negative_filter_does_not_force_an_observed_value():
    schema, graph = fixture(); fn = function()
    fn['steps'][1]['arguments']['conditions'][0]['exclude'] = True
    constrained, receipt = constrain_slots(fn, schema, graph)
    assert receipt == [] and constrained == fn


def test_long_values_are_not_injected_and_distinct_fields_are_not_pooled():
    schema, graph = fixture(); fn = function()
    graph['data_facts'][0]['value'] = 'x' * 4097
    constrained, receipt = constrain_slots(fn, schema, graph)
    assert receipt[0]['status'] == 'vocabulary_too_large_unconstrained'
    assert constrained['parameters'][0]['slot']['enum'] is None
    schema['data_properties'].append({**schema['data_properties'][0], 'id': 'other'})
    fn['steps'][1]['arguments']['conditions'].append({'field': 'other', 'values': [{'$param': 'region'}]})
    constrained, receipt = constrain_slots(fn, schema, graph)
    assert receipt[0]['status'] == 'multiple_fields_unconstrained'
    assert constrained['parameters'][0]['slot']['enum'] is None


def test_empty_result_is_not_a_projected_record_error_and_binding_survives(monkeypatch, tmp_path):
    from fibo_hybridqa import function_calls_v6 as calls
    schema, graph = fixture(); fn = function()
    binding = {'slots': {'region': {'value': 'absent'}}, 'categorical_candidates': []}
    monkeypatch.setattr(calls, 'extract_arguments', lambda *_: ({'region': 'absent'}, binding))
    records = exercise(None, 'Question', schema, graph, [fn], [
        {'function_id': fn['id'], 'arguments': None, 'purpose': 'Query-bound', 'expectation': 'nonempty'}], tmp_path)
    row = records[0]
    assert row['status'] == 'failed' and row['error_code'] == 'EMPTY_RESULT'
    assert 'projected records' not in row['error']
    assert row['parameter_extraction']['arguments'] == {'region': 'absent'}
    detail = row['empty_result_diagnostic']
    assert detail['first_empty_step'] == 'filtered' and detail['input_count'] == 2
    assert detail['observed_field_values'][0]['values'] == ['Southern Europe']
    assert detail['resolved_conditions']['conditions'][0]['values'] == ['absent']


def test_nonempty_record_output_still_has_type_error():
    schema, graph = fixture(); fn = function(); fn['output_step'] = 'teams'
    # project_properties produces rows; answer-ready outputs cannot be records.
    fn['steps'].append({'id': 'project', 'operator': 'project_properties',
                        'arguments': {'entities': {'$step': 'teams'}, 'property_names': ['region']}})
    fn['output_step'] = 'project'
    with pytest.raises(ValueError, match='OUTPUT_TYPE'):
        run_function(fn, {'region': 'Southern Europe'}, schema, graph)


def test_helper_can_still_return_empty_list():
    schema, graph = fixture(); fn = function(); fn['answer_ready'] = False
    assert run_function(fn, {'region': 'absent'}, schema, graph)['value'] == []


def test_agent_failure_also_preserves_binding_and_empty_step(monkeypatch, tmp_path):
    from fibo_hybridqa import paper_function_agent_v6 as agent
    schema, graph = fixture(); fn = function()
    binding = {'arguments': {'region': 'absent'}, 'query_extraction': {'slots': {}}, 'result_bindings': []}
    monkeypatch.setattr(agent, 'bind_arguments', lambda *_: ({'region': 'absent'}, binding))
    monkeypatch.setattr(s, 'invoke', lambda *args: (agent.Action.model_validate({
        'action': 'call_function', 'function_id': fn['id']}).model_dump(), 'key'))
    result = agent.run_agent(None, 'prompt', 'Question', schema, graph, tmp_path, max_turns=1, functions=[fn])
    observation = result['events'][0]['observation']
    assert observation['value'] == [] and observation['empty'] is True
    assert observation['parameter_extraction'] == binding
    assert observation['empty_result_diagnostic']['first_empty_step'] == 'filtered'


def test_judge_actions_distinguish_pending_and_retained_versions():
    schema, _ = fixture()
    pending = [{'id': 'lookup'}]
    inventory = repair_targets(schema, [], pending)
    assert inventory[-1]['allowed_actions'] == ['add']
    d = diagnosis(); d['suggestions'][0]['action'] = 'modify'
    with pytest.raises(ValueError, match='target_id=lookup, status=pending_candidate_not_in_F.*Use action=add'):
        validate_review(d, {'text': 'Teams'}, {'agent_trace': {}}, schema, [], pending)
    assert d['suggestions'][0]['action'] == 'modify'  # Never rewrite suggestions.
    assert validate_review(d, {'text': 'Teams'}, {'agent_trace': {}}, schema, pending, pending)
    assert repair_targets(schema, pending, pending)[-1]['allowed_actions'] == ['modify', 'delete']


def test_review_failure_retains_audits_and_exact_response_cache(monkeypatch, tmp_path):
    schema, graph = fixture()
    record = {'graph': graph, 'functions': [], 'tests': [], 'trace': {'events': []}, 'metrics': {}}
    def invoke(*args):
        assert args[2]['review_contract']['repair_targets']
        raise s.ModelResponseValidationError('Invalid action', tmp_path/'failed-key.json', 'key')
    monkeypatch.setattr(s, 'invoke', invoke)
    with pytest.raises(s.ModelResponseValidationError):
        review(None, 'judge', {}, 'Question', {}, schema, record, {}, {}, {}, tmp_path/'cache', tmp_path/'review')
    receipt = json.loads((tmp_path/'review/review_failure.json').read_text())
    assert receipt['status'] == 'review_protocol_failed' and not receipt['question_complete']
    assert receipt['request_key'] == 'key'
    assert (tmp_path/'review/function_semantic_audit.json').exists()


def test_failed_validation_records_three_attempts_and_cache(tmp_path):
    class Response(s.Strict):
        ok: bool
    class Invalid(Client):
        def complete(self, *_):
            return '{"ok":false}', {}, 'stop'
    def validate(value):
        raise ValueError('Invalid action for lookup; use add')
    with pytest.raises(s.ModelResponseValidationError) as caught:
        s.invoke(Invalid(), 'judge', {}, Response, validate, tmp_path)
    cache = json.loads(Path(caught.value.cache_path).read_text())
    assert len(cache['attempts']) == 3
    assert 'use add' in cache['attempts'][-1]['validation_error']


def test_launcher_saves_specific_stage_and_redacts_secrets(monkeypatch, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
    import dotenv
    import run_random_five_pilot_v1 as pilot
    monkeypatch.setattr(dotenv, 'dotenv_values', lambda _: {'OPENAI_API_KEY': 'secret-api-value'})
    (tmp_path/'request_events.jsonl').write_text('{"stage":"judge","status":"completed"}\n')
    try:
        raise s.ModelResponseValidationError('bad target; secret-api-value', 'failed-response.json', 'key')
    except ValueError as exc:
        receipt = pilot.failure_receipt(tmp_path, exc)
    assert receipt['last_request_stage'] == 'judge'
    assert 'secret-api-value' not in json.dumps(receipt)
    assert receipt['response_cache_path'] == 'failed-response.json'
    assert receipt['frames'] and 'bad target' in receipt['detail']
