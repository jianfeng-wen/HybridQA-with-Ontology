from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.oak_runtime_v6 import dispatch
from fibo_hybridqa.matching_policy_v6 import prepare_matching, catalog
from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.ontology_evaluation_v6 import validate_review, partition, stop_receipt, review, suggestion_application


def fixture():
    ev = [{'source_id': 'text', 'quote': 'Teams'}]
    base = dict(label='Team', description='Business type', evidence=ev, origin='explicit')
    schema = policy.Schema.model_validate({'classes': [{'id': 'Team', **base}],
        'data_properties': [{'id': 'region', **base, 'domain': 'Team', 'datatype': 'string',
                             'semantic_role': 'region'}]}).model_dump()
    graph = {'entities': [{'id': 'a', 'class_id': 'Team', 'label': 'Alpha FC', 'evidence': ev},
                          {'id': 'b', 'class_id': 'Team', 'label': 'Alpha FC Reserves', 'evidence': ev}],
             'object_facts': [], 'data_facts': [{'id': 'd', 'subject': 'a', 'predicate': 'region',
                                                'value': 'Southern Europe', 'unit': None, 'evidence': ev}], 'issues': []}
    return schema, graph


def test_v6_categorical_case_and_space_matching_preserves_source():
    schema, graph = fixture()
    before = deepcopy(graph)
    entities, _ = dispatch('lookup_entities', {'entity_types': ['Team']}, schema, graph)
    found, support = dispatch('filter_categorical', {'entities': entities,
        'conditions': [{'field': 'region', 'values': ['  southern   Europe ']}]}, schema, graph)
    assert [v['id'] for v in found['entities']] == ['a']
    assert found['entities'][0]['properties']['region'] == 'Southern Europe'
    assert graph == before


def test_v6_name_exact_first_does_not_return_all_fuzzy_matches():
    schema, graph = fixture()
    result, _ = dispatch('lookup_entities', {'entity_types': ['Team'], 'name_query': 'alpha fc', 'fuzzy': True}, schema, graph)
    assert [v['id'] for v in result['entities']] == ['a']
    # Two exact business identities remain ambiguous; no top_k=1 workaround.
    graph['entities'].append({**graph['entities'][0], 'id': 'a2'})
    result, _ = dispatch('lookup_entities', {'entity_types': ['Team'], 'name_query': 'ALPHA FC'}, schema, graph)
    assert {v['id'] for v in result['entities']} == {'a', 'a2'}


def test_normalization_does_not_relax_explicit_property_filters():
    schema, graph = fixture()
    result, _ = dispatch('lookup_entities', {'property_filters': {'region': 'southern Europe'}}, schema, graph)
    assert result['entities'] == []
    args = prepare_matching('lookup_entities', {'name_query': 'missing'}, {'entities': []})
    assert args['min_score'] == catalog()['lookup_entities']['arguments']['properties']['min_score']['default'] == .8


def test_query_entity_resolver_also_uses_v6_exact_first(monkeypatch, tmp_path):
    from fibo_hybridqa import frozen_function_agent as base
    from fibo_hybridqa.function_calls_v6 import extract_arguments
    schema, graph = fixture()
    monkeypatch.setattr(base, 'extract_runtime_slots', lambda **_: {
        'arguments': {'team': 'Alpha FC'}, 'slots': {'team': {'value': 'Alpha FC', 'evidence': 'Alpha FC'}}})
    function = {'description': 'Resolve a team', 'parameters': [{
        'name': 'team', 'kind': 'entity', 'class_id': 'Team', 'required': True,
        'slot': {'type': 'string', 'description': 'Team name'},
        'resolver': {'class_id': 'Team', 'property_id': None, 'match': 'name', 'min_score': .1}}]}
    arguments, proof = extract_arguments(None, 'Alpha FC', function, schema, graph, tmp_path)
    assert arguments == {'team': 'a'}
    assert proof['resolutions'][0]['slot_value'] == 'Alpha FC'


def test_unused_maximum_is_reported_without_changing_admission_or_using_gold():
    fn = {'id': 'selectTop', 'output_step': 'ids', 'steps': [
        {'id': 'rows', 'operator': 'lookup_entities', 'arguments': {}},
        {'id': 'max', 'operator': 'aggregate_values', 'arguments': {'items': {'$step': 'rows'}}},
        {'id': 'ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'rows'}}}]}
    row = audit([fn], [dict(function_id='selectTop', status='passed', arguments={}, purpose='Select maximum',
                           result={'value': ['a', 'b']})])[0]
    assert row['findings'][0]['code'] == 'UNUSED_COMPUTATION'
    assert row['tests'][0]['execution_status'] == 'passed'
    assert row['uses_gold'] is row['affects_catalog_admission'] is False
    fn['steps'].insert(2, {'id': 'filtered', 'operator': 'filter_numeric', 'arguments': {
        'entities': {'$step': 'rows'}, 'conditions': [{'field': 'score', 'equals': {'$step': 'max', 'path': ['value']}}]}})
    fn['steps'][-1]['arguments']['items'] = {'$step': 'filtered'}
    assert audit([fn], [])[0]['findings'] == []


def diagnosis():
    return {'summary': 'Function is missing', 'task_assessment': {'verdict': 'unsupported',
            'reason': 'No callable path', 'reference_alignment': 'No grounded answer returned'},
            'issues': [{'id': 'i1', 'category': 'function_coverage', 'observation': 'No function',
                        'execution_refs': ['agent_trace'], 'root_cause_hypothesis': 'Missing path',
                        'repair_action': 'Add a source-grounded path',
                        'acceptance': [{'kind': 'function_execution', 'description': 'Execute the path'}], 'blocking': True}],
            'suggestions': [{'target_kind': 'function', 'target_id': 'lookup', 'action': 'add',
                             'delta': {'description': 'Return a source-backed value'},
                             'reason': 'Missing tool', 'issue_ids': ['i1']}]}


def test_structured_repair_contract_validates_targets_and_partitions():
    schema, _ = fixture()
    d = validate_review(diagnosis(), {'text': 'Teams'}, {'agent_trace': {}}, schema, [])
    assert partition(d)['functions'][0]['delta']
    assert partition(d)['schema'] == []
    invalid = deepcopy(d)
    invalid['suggestions'][0]['action'] = 'modify'
    with pytest.raises(ValueError, match='existing kernel'):
        validate_review(invalid, {'text': 'Teams'}, {'agent_trace': {}}, schema, [])
    invalid = deepcopy(d); invalid['suggestions'] = []
    with pytest.raises(ValueError, match='structured repair'):
        validate_review(invalid, {'text': 'Teams'}, {'agent_trace': {}}, schema, [])


def test_single_matching_suggestion_links_equivalent_blocking_issue():
    schema, _ = fixture()
    value = diagnosis()
    coverage = deepcopy(value['issues'][0])
    coverage.update(id='i2', category='function_coverage', target_id=None)
    value['issues'].append(coverage)
    checked = validate_review(value, {'text': 'Teams'}, {'agent_trace': {}}, schema, [])
    suggestion = checked['suggestions'][0]
    assert suggestion['issue_ids'] == ['i1', 'i2']
    assert any(note.startswith('ISSUE_LINK_NORMALIZED:') for note in suggestion['validation_notes'])


def test_unique_explicit_but_different_kind_suggestion_is_retained_for_repair_review():
    schema, _ = fixture()
    value = diagnosis()
    value['issues'][0].update(category='function', target_id='lookup')
    value['suggestions'][0].update(target_kind='entity_type', target_id='Team', action='modify')
    checked = validate_review(value, {'text': 'Teams'}, {'agent_trace': {}}, schema, [])
    assert any(note.startswith('ISSUE_TARGET_KIND_REVIEW:')
               for note in checked['suggestions'][0]['validation_notes'])


def test_budget_exhaustion_is_not_reported_as_judge_pass():
    d = diagnosis()
    assert stop_receipt(d, 1, 1)['stop_reason'] == 'iteration_budget_exhausted'
    assert stop_receipt(d, 1, 1)['review_passed'] is False
    d['issues'] = []; d['suggestions'] = []
    assert stop_receipt(d, 0, 1)['stop_reason'] == 'no_blocking_fault'


def test_add_existing_target_normalizes_only_suggestion_and_preserves_original():
    schema, _ = fixture(); d = diagnosis()
    d['issues'][0]['category']='schema'
    d['suggestions'][0].update(target_kind='entity_type',target_id='Team',action='add')
    original=deepcopy(d);before=deepcopy(schema)
    checked=validate_review(d,{'text':'Teams'},{'agent_trace':{}},schema,[])
    suggestion=checked['suggestions'][0]
    assert suggestion['action']=='modify'
    assert suggestion['delta']==original['suggestions'][0]['delta']
    assert any(note.startswith('ACTION_NORMALIZED:') for note in suggestion['validation_notes'])
    assert d==original and schema==before


def test_review_receives_whole_kernel_trace_score_and_writes_partition(monkeypatch, tmp_path):
    schema, graph = fixture()
    record = {'graph': graph, 'functions': [], 'tests': [], 'trace': {'events': []},
              'metrics': {'em': 0., 'f1': 0., 'answer': None, 'abstained': True}}
    def invoke(client, prompt, payload, model, validator, cache):
        assert payload['schema'] == schema and payload['graph'] == graph
        assert payload['trajectory']['agent_trace'] == record['trace'] and payload['evaluation'] == record['metrics']
        assert 'training_reference' in payload and 'source' not in payload
        assert payload['training_reference']=={'answer_text':'reference'}
        assert set(payload) == {'schema','graph','functions','trajectory','evaluation','training_reference','review_contract'}
        assert payload['functions'] == [] and 'function_semantic_audit' in payload['trajectory']
        return validator(diagnosis()), 'judge-key'
    monkeypatch.setattr(s, 'invoke', invoke)
    d = review(None, 'judge', {}, 'Question', {'answer_text': 'reference'}, schema, record,
               {}, {}, {'text': 'Teams'}, tmp_path/'cache', tmp_path/'receipt')
    assert d['suggestions'][0]['action'] == 'add'
    assert (tmp_path/'receipt/ontology_evaluation.json').exists()


def test_recording_a_suggestion_is_not_recording_an_applied_patch():
    schema, _ = fixture()
    d = diagnosis()
    rows = suggestion_application(d, schema, [], schema, [])
    assert rows[0]['requested_action_observed'] is False
    rows = suggestion_application(d, schema, [], schema, [{'id': 'lookup'}])
    assert rows[0]['requested_action_observed'] is True
    assert rows[0]['delta_semantics_verified'] is False


@pytest.mark.parametrize('mode', ['budget', 'resolved', 'clean', 'multi', 'rejected_initial', 'rejected_extra', 'transport', 'truncated', 'judge_protocol_extra'])
def test_real_training_controller_rejudges_and_splits_next_round_feedback(monkeypatch, tmp_path, mode):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    import run_hybridqa_function_v6 as driver
    schema, graph = fixture()
    graph['graph_quality'] = {'passed': True, 'issues': []}
    questions = [{'id': str(n), 'context_id': str(n), 'question': 'Question '+str(n)} for n in (1, 2)]
    monkeypatch.setattr(driver, 'load_inputs', lambda: ({str(n): {'context_id': str(n),
        'table':{'header_rows':[0],'cells':[]}, 'paragraphs':[]} for n in (1, 2)}, questions,
                                                        {'1': {}, '2': {}}, None))
    monkeypatch.setattr(driver, 'sampled_source', lambda _: {})
    monkeypatch.setattr(s, 'source_material', lambda _: {'text': 'Teams'})
    monkeypatch.setattr(driver, 'sha', lambda _: 'hash')
    monkeypatch.setattr(driver, 'inference_protocol', lambda: {})
    monkeypatch.setattr(driver, 'model_roles', lambda: {'judge': {'model': 'test'}})
    monkeypatch.setattr(driver, 'role_environment', lambda _: {})
    class Client:
        def __init__(self, _): self.env = {'OPENAI_MODEL': 'test'}
        def close(self): pass
    monkeypatch.setattr(driver, 'ModelClient', Client)
    monkeypatch.setattr(driver, 'analyze', lambda *_: ({'needs': []}, 'req'))
    monkeypatch.setattr(driver, 'coverage_report', lambda *_: {})
    monkeypatch.setattr(driver, 'schema_logic', lambda *_: True)
    monkeypatch.setattr(driver, 'export_schema', lambda *_: None)
    monkeypatch.setattr(driver, 'export_graph', lambda *_: None)
    events, draft_feedback, compose_feedback = [], [], []
    repair_counts={}
    evidence_config={'enabled':True,'version':'controller-test'} if mode=='multi' else None
    evidence_observation={'enabled':True,'status':'not_applicable'} if evidence_config else None
    def invoke(client, prompt, payload, model, validator, cache):
        if model is driver.Draft:
            draft_feedback.append(payload['previous_feedback'])
            return {'schema_patch': {'classes_upsert': schema['classes'],
                                     'data_properties_upsert': schema['data_properties'],
                                     'rationale': 'Business types'}, 'coverage': []}, 'draft'
        assert model is driver.RequirementRepair
        assert payload.get('candidate_evidence')==evidence_observation
        events.append('repair')
        if mode=='transport':raise RuntimeError('Model transport failed after 6 attempts')
        if mode=='truncated':raise s.ModelOutputTruncatedError('Output budget exhausted')
        round_number=len(draft_feedback)
        repair_counts[round_number]=repair_counts.get(round_number,0)+1
        if mode=='rejected_initial' or (mode=='rejected_extra' and repair_counts[round_number]==2):
            raise s.ModelResponseValidationError('PROGRAM_TYPE: needs ID list',str(tmp_path/'failed.json'),'failed-key')
        return {'schema_patch': {'rationale': 'Keep'}, 'function_patch': {'upsert': [], 'remove_ids': [], 'tests': [], 'rationale': 'Keep'},
                'requirement_coverage': []}, 'repair'
    monkeypatch.setattr(s, 'invoke', invoke)
    def evaluate(*args, **kwargs):
        assert kwargs.get('evidence_config')==evidence_config
        events.append('eval')
        if kwargs.get('fixed_proposal') is None:
            compose_feedback.append(kwargs.get('feedback'))
        return {'schema': deepcopy(schema), 'graph': deepcopy(graph), 'functions': [], 'tests': [],
                'trace': {'events': []}, 'candidate_evidence':evidence_observation,
                'metrics': {'em': 0., 'f1': 0., 'answer': None, 'abstained': True}}
    monkeypatch.setattr(driver, 'evaluate', evaluate)
    def judge(*args):
        assert args[6]['metrics']['em'] == 0.  # Eval result already exists at Judge.
        events.append('judge')
        if mode=='judge_protocol_extra' and args[-1].name=='review':
            raise s.ModelResponseValidationError('invalid Judge references','judge-failed.json','judge-key')
        d = diagnosis()
        if mode == 'clean' or (mode == 'resolved' and args[-1].name == 'final_review'):
            d['issues'] = []; d['suggestions'] = []
            d['task_assessment']['verdict'] = 'supported'
        return d
    monkeypatch.setattr(driver, 'review_ontology', judge)
    if mode in ('transport','truncated','judge_protocol_extra'):
        expected_error={'transport':RuntimeError,'truncated':s.ModelOutputTruncatedError,'judge_protocol_extra':s.ModelResponseValidationError}[mode]
        with pytest.raises(expected_error):
            driver.train(tmp_path/'train',[1,2],max_joint_repairs=3)
        assert not (tmp_path/'train/questions/001/result.json').exists()
        return
    driver.train(tmp_path / 'train', [1, 2], max_joint_repairs=3 if mode in ('multi','rejected_initial','rejected_extra') else 1,evidence_config=evidence_config)
    expected=(['eval','judge','repair'] if mode=='rejected_initial' else
              ['eval','judge','repair','eval','judge','repair'] if mode=='rejected_extra' else
              ['eval', 'judge'] if mode == 'clean' else ['eval', 'judge']+['repair','eval','judge']*(3 if mode=='multi' else 1))
    assert events == expected * 2
    assert draft_feedback == [None, []]
    if mode in ('budget','multi','rejected_initial','rejected_extra'):
        assert compose_feedback[1][0]['target_kind'] == 'function'
    else:
        assert compose_feedback[1] == []
    import json
    result = json.loads((tmp_path/'train/questions/002/review_stop.json').read_text())
    assert result['stop_reason'] == ('repair_failed' if mode.startswith('rejected_') else 'iteration_budget_exhausted' if mode in ('budget','multi') else 'no_blocking_fault')
    assert result['review_passed'] is (mode not in ('budget','multi','rejected_initial','rejected_extra'))
    if mode.startswith('rejected_'):
        suffix='repairs/002/' if mode=='rejected_extra' else ''
        receipt=json.loads((tmp_path/'train/questions/002'/suffix/'repair_error.json').read_text())
        assert receipt['status']=='repair_proposal_rejected' and not receipt['candidate_adopted']
        assert receipt['request_key']=='failed-key'
    observations = tmp_path/'train/impact_observations'
    assert driver.read(observations/'002.json')['routing']['possible_prior_contexts']==1
    if mode=='clean':
        calls = events.copy()
        driver.train(tmp_path/'train',[1,2],evidence_config=evidence_config)
        assert calls==events
        driver.train(tmp_path/'off',[1,2],observe_impact=False,evidence_config=evidence_config)
        assert events==calls*2
        assert not (tmp_path/'off/impact_observations').exists()
        for name in ('summary.json','schema_final.json','functions_final.json','questions/002/graph_adopted.json',
                     'questions/002/result.json','questions/002/new_probes.json'):
            assert (tmp_path/'off'/name).read_bytes()==(tmp_path/'train'/name).read_bytes()
