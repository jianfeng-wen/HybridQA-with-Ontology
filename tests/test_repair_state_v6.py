"""Repair-state regression checks independent of model output quality."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.test_bindings_v6 import rebind_tests
from fibo_hybridqa.hybridqa_data import prediction_text
from fibo_hybridqa import paper_function_agent_v6 as agent

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import run_hybridqa_function_v6 as driver


def entity(identifier, source='paragraph', label='World Cup'):
    return {'id': identifier, 'class_id': 'Edition', 'label': label,
            'evidence': [{'source_id': source, 'quote': label}]}


def test_fixture_identity_requires_unique_type_label_and_source():
    functions = [{'id': 'find', 'parameters': [{'name': 'edition', 'kind': 'entity'}],
                  'steps': [{'selector': 'old'}]}]
    tests = [{'function_id': 'find', 'arguments': {'edition': 'old'}}]
    originals = deepcopy((functions, tests))
    rebound, receipts = rebind_tests(tests, functions, {'entities': [entity('old')]},
                                    {'entities': [entity('new')]})
    assert rebound[0]['arguments']['edition'] == 'new'
    assert receipts[0]['changes_function_body'] is False
    assert (functions, tests) == originals
    for replacements in ([entity('new'), entity('other')], [entity('new', source='unrelated')]):
        with pytest.raises(ValueError, match='TEST_IDENTITY'):
            rebind_tests(tests, functions, {'entities': [entity('old')]}, {'entities': replacements})


def test_typed_numeric_lists_serialize_without_float_artifacts():
    assert prediction_text({'kind': 'list', 'value': [2015.0, 1.25, 0]}) == '2015 1.25 0'
    assert prediction_text({'kind': 'list', 'value': ['2015.0']}) == '2015.0'
    with pytest.raises(ValueError, match='Nonfinite'):
        prediction_text({'kind': 'list', 'value': [float('nan')]})


def test_raw_query_entity_suggestion_is_checked_but_resolved_id_is_used(monkeypatch, tmp_path):
    fn = {'parameters': [{'name': 'edition', 'kind': 'entity', 'slot': {'description': 'edition'}}]}
    monkeypatch.setattr(agent, 'extract_arguments', lambda *args: (
        {'edition': 'real-id'}, {'slots': {'edition': {'value': 'World Cup'}}}))
    args, receipt = agent.bind_arguments(None, '', fn, {}, {}, tmp_path, {'edition': 'World Cup'}, {})
    assert args == {'edition': 'real-id'}
    with pytest.raises(ValueError, match='ARGUMENT_SOURCE'):
        agent.bind_arguments(None, '', fn, {}, {}, tmp_path, {'edition': 'invented'}, {})


def test_repeated_invalid_agent_actions_stop_with_diagnostic(monkeypatch, tmp_path):
    calls = []
    def invoke(*args):
        calls.append(1)
        return {'action': 'call_function', 'function_id': 'missing', 'arguments': {}}, 'request'
    monkeypatch.setattr(agent.s, 'invoke', invoke)
    trace = agent.run_agent(None, '', '', {}, {}, tmp_path, functions=[])
    assert len(calls) == 3
    assert trace['reason'] == 'rejected_action_budget'
    assert 'FUNCTION_UNAVAILABLE' in trace['remaining_kernel_gap']


def test_function_only_repair_rebuilds_without_old_graph(monkeypatch, tmp_path):
    graph = {'entities': [], 'object_facts': [], 'data_facts': [{'id': 'source-fact'}]}
    before = deepcopy(graph)
    monkeypatch.setattr(driver, 'build_graph', lambda *a, **k: (deepcopy(graph),'key',{'units':['fresh-unit']}))
    monkeypatch.setattr(driver, 'export_graph', lambda *a: None)
    monkeypatch.setattr(driver, 'check_function_proposal', lambda p, proposal, *a: proposal)
    monkeypatch.setattr(driver, 'validate_portability', lambda *a: None)
    monkeypatch.setattr(driver, 'portability_report', lambda *a: {})
    monkeypatch.setattr(driver.s, 'patch_functions', lambda *a: ([], []))
    monkeypatch.setattr(driver, 'execute_tests', lambda *a: [])
    monkeypatch.setattr(driver, 'select_catalog', lambda *a: ([], {}))
    monkeypatch.setattr(driver, 'run_agent', lambda *a, **k: {'events': [], 'answer': None})
    monkeypatch.setattr(driver, 'score', lambda *a: {'em': 0})
    result = driver._evaluate(None, {'agent': '', 'build': ''}, tmp_path, {'question': 'question'},
        {'context_id': 'source'}, {}, [], {}, {}, {}, tmp_path / 'cache',
        fixed_proposal={'upsert': []}, base_graph=graph)
    assert {k:v for k,v in result['graph'].items() if k != 'graph_quality'} == before
    assert result['graph']['graph_quality']['passed'] and graph == before
    assert result['source_units'] == {'units': ['fresh-unit']}
    assert not (tmp_path / 'graph_reuse.json').exists()


def test_failed_evaluation_returns_diagnostic_instead_of_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, 'score', lambda *a: {'em': 0})
    result = driver.failed_evaluation(tmp_path, {}, [], {}, {}, ValueError('invalid graph'), 'build_failed')
    assert result['trace']['reason'] == 'build_failed'
    assert result['source_units'] == {}
