from copy import deepcopy
from pathlib import Path
import sys

import pytest
from fibo_hybridqa import candidate_review_v6 as runtime
from fibo_hybridqa import sequential_schema_v4 as s
from test_candidate_evidence_v6 import fixture
from test_ontology_evaluation_v6 import fixture as kernel, diagnosis
from fibo_hybridqa.ontology_evaluation_v6 import review, apply_evidence_obligations


def traced():
    source, graph = fixture()
    rows = [{'id': e['id'], 'properties': {'name': e['label'], 'club_name': e['label']}}
            for e in graph['entities'] if e['id'] != 'city']
    function = {'id': 'f', 'output_step': 'names', 'steps': [
        {'id': 'lookup', 'operator': 'lookup_entities', 'arguments': {}},
        {'id': 'teams', 'operator': 'traverse_relations', 'arguments': {'relation_types': ['has_team'], 'direction': 'outgoing'}},
        {'id': 'names', 'operator': 'column_values', 'arguments': {'items': {'$step': 'teams'}, 'field': 'club_name'}}]}
    value = ['Alpha', 'Beta']
    trace = {'answer': {'kind': 'list', 'value': value}, 'support_result_ids': ['r1'], 'events': [
        {'turn': 1, 'observation': {'result_id': 'r1', 'function_id': 'f', 'value': value,
          'trace': [{'step_id': 'lookup', 'value': {'entities': [{'id': 'city'}]}},
                    {'step_id': 'teams', 'value': {'entities': rows}}, {'step_id': 'names', 'value': value}]}}]}
    return source, graph, [function], trace


def config():
    return {'enabled': True, 'version': 'test', 'model': 'test', 'cache_dir': 'test', 'max_candidates': 32}


def encoder(limit=512):
    tokenizers = pytest.importorskip('tokenizers')
    tokenizer = tokenizers.Tokenizer(tokenizers.models.WordLevel({'[UNK]': 0}, unk_token='[UNK]'))
    tokenizer.pre_tokenizer = tokenizers.pre_tokenizers.Whitespace()
    tokenizer.enable_truncation(max_length=limit)
    class Encoder:
        model = type('Model', (), {'tokenizer': tokenizer})()
        def rerank(self, question, documents): return [-float(i) for i, _ in enumerate(documents)]
    return Encoder()


def test_audit_is_optional_and_preserves_answer_and_kernel(monkeypatch, tmp_path):
    source, graph, functions, trace = traced(); original = deepcopy((graph, functions, trace))
    assert runtime.audit('', source, graph, functions, trace, tmp_path, None) is None
    monkeypatch.setattr(runtime, 'encoder_at', lambda _: encoder())
    result = runtime.audit('Question', source, graph, functions, trace, tmp_path, config())
    assert result['status'] == 'completed'
    assert result['ranking']['status'] == 'completed'
    assert result['decision']['status'] == 'ambiguous_multiple_source_backed_candidates'
    assert result['pending_source_identity_review']
    assert (graph, functions, trace) == original
    assert not result['answer_changed']


def test_context_limit_skips_ranking_without_discarding_evidence(monkeypatch, tmp_path):
    source, graph, functions, trace = traced()
    monkeypatch.setattr(runtime, 'encoder_at', lambda _: encoder(limit=2))
    result = runtime.audit('Question', source, graph, functions, trace, tmp_path, config())
    assert result['ranking']['status'] == 'skipped_context_limit'
    assert len(result['candidates']) == 2
    assert result['provenance_validation']['conforms']


def test_unsupported_shapes_and_changed_final_answer_are_explicit(tmp_path):
    source, graph, functions, trace = traced()
    trace['answer']['value'] = ['Alpha']
    assert runtime.audit('', source, graph, functions, trace, tmp_path, config())['reason'] == 'agent_answer_differs_from_full_projection'
    trace['answer'] = {'kind': 'numeric', 'value': 0}
    assert runtime.audit('', source, graph, functions, trace, tmp_path, config())['status'] == 'not_applicable'


def test_judge_sees_compact_audit_and_cannot_clear_ambiguous_task(monkeypatch, tmp_path):
    schema, graph = kernel()
    record = {'graph': graph, 'functions': [], 'tests': [], 'trace': {'events': []}, 'metrics': {},
              'candidate_evidence': {'enabled': True, 'status': 'completed', 'candidates': [{'label': 'Alpha'}]}}
    def invoke(client, prompt, payload, model, validator, cache):
        assert payload['trajectory']['candidate_evidence'] == record['candidate_evidence']
        assert payload['review_contract']['execution_refs']['candidate:0'].endswith('/0')
        assert 'source' not in payload and 'training_reference' not in payload
        d = diagnosis(); d['suggestions'] = []; d['issues'] = []
        d['task_assessment']['verdict'] = 'ambiguous'
        assert validator(d)
        effective, added = apply_evidence_obligations(d,record['candidate_evidence'])
        assert added and effective['issues'][0]['blocking']
        d['task_assessment']['verdict'] = 'supported'
        record['candidate_evidence']['pending_source_identity_review'] = True
        effective, added = apply_evidence_obligations(d,record['candidate_evidence'])
        assert added[0]['id']=='runtime_evidence_pending_source_identity'
        assert not d['issues']
        record['candidate_evidence']['pending_source_identity_review'] = False
        return validator(d), 'key'
    monkeypatch.setattr(s, 'invoke', invoke)
    assert review(None, '', {}, '', {}, schema, record, {}, {}, {'text': 'Teams'}, tmp_path/'cache', tmp_path/'review')


def test_driver_attaches_audit_before_scoring(monkeypatch, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
    import run_hybridqa_function_v6 as driver
    order = []
    monkeypatch.setattr(driver, 'build_graph', lambda *a, **k: ({'entities': []}, '', {}))
    monkeypatch.setattr(driver, 'export_graph', lambda *a: None)
    monkeypatch.setattr(driver, 'check_function_proposal', lambda p, value, *a: value)
    monkeypatch.setattr(driver, 'validate_portability', lambda *a: None)
    monkeypatch.setattr(driver, 'portability_report', lambda *a: {})
    monkeypatch.setattr(s, 'patch_functions', lambda *a: ([], []))
    monkeypatch.setattr(driver, 'execute_tests', lambda *a: [])
    monkeypatch.setattr(driver, 'select_catalog', lambda *a: ([], {}))
    monkeypatch.setattr(driver, 'run_agent', lambda *a, **k: {'answer': None})
    def audit(*a):
        order.append('audit'); assert a[-1] == config(); return {'status': 'completed'}
    monkeypatch.setattr(driver, 'candidate_audit', audit)
    def score(*a):order.append('score'); return {}
    monkeypatch.setattr(driver, 'score', score)
    record = driver._evaluate(None, {'build': '', 'agent': ''}, tmp_path, {'question': ''},
        {'context_id': ''}, {}, [], {}, {}, {}, tmp_path, fixed_proposal={'upsert': []}, evidence_config=config())
    assert order == ['audit', 'score']
    assert record['candidate_evidence']['status'] == 'completed'
