from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.ontology_evaluation_v6 import validate_review, review
from test_ontology_evaluation_v6 import fixture, diagnosis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import resume_random_five_pilot_v1 as resume


def test_graph_fact_ids_are_execution_refs_and_never_original_sources():
    schema, _ = fixture(); d = diagnosis()
    key = 'graph:data_facts:d'
    d['issues'][0]['evidence'] = [{'source_id': key, 'quote': 'value: Southern Europe'}]
    original = deepcopy(d)
    with pytest.raises(ValueError, match='Use execution_refs=.*graph:data_facts:d'):
        validate_review(d, {'text': 'Teams'}, {key: {}, 'agent_trace': {}}, schema, [])
    assert d == original
    d['issues'][0]['evidence'] = []; d['issues'][0]['execution_refs'] = [key]
    assert validate_review(d, {'text': 'Teams'}, {key: {}}, schema, [])


def test_only_exact_original_quotes_are_accepted():
    schema, _ = fixture(); d = diagnosis()
    d['issues'][0]['evidence'] = [{'source_id': 'text', 'quote': '1996-11-01'}]
    with pytest.raises(ValueError, match='without adding labels, normalizing dates'):
        validate_review(d, {'text': '1 November 1996'}, {'agent_trace': {}}, schema, [])
    d['issues'][0]['evidence'][0]['quote'] = '1 November 1996'
    assert validate_review(d, {'text': '1 November 1996'}, {'agent_trace': {}}, schema, [])


def test_question_cannot_be_laundered_into_original_evidence():
    schema, _ = fixture(); d = diagnosis()
    d['issues'][0]['evidence'] = [{'source_id': 'question', 'quote': 'Which teams?'}]
    with pytest.raises(ValueError, match='Use execution_refs=.*question'):
        validate_review(d, {'text': 'Teams'}, {'agent_trace': {}, 'question': {}}, schema, [])


def test_review_exposes_exact_graph_records_and_source_id_policy(monkeypatch, tmp_path):
    schema, graph = fixture()
    record = {'graph': graph, 'functions': [], 'tests': [], 'trace': {'events': []}, 'metrics': {}}
    def invoke(client, prompt, payload, model, validator, cache):
        refs=payload['review_contract']['execution_refs']
        assert refs['graph:data_facts:d'] == '/graph/data_facts/0'
        assert refs['graph:entities:a'] == '/graph/entities/0'
        assert payload['trajectory']['question'] == 'Which teams?'
        assert payload['review_contract']['original_source_ids'] == ['text']
        d = diagnosis(); d['issues'][0]['execution_refs'] = ['graph:data_facts:d']
        return validator(d), 'key'
    monkeypatch.setattr(s, 'invoke', invoke)
    assert review(None, '', {}, 'Which teams?', {}, schema, record, {}, {}, {'text': 'Teams'},
                  tmp_path/'cache', tmp_path/'review')


def parent_fixture(tmp_path, monkeypatch):
    parent = tmp_path/'parent'; parent.mkdir()
    schema, _ = fixture()
    empty = resume.Schema().model_dump()
    manifest = {'indices': [18, 19, 24, 27, 35], 'seed': 20261209,
                'implementation_sha256': {}, 'raw_inputs_sha256': {}}
    s.save(parent/'pilot_manifest.json', manifest)
    for n, previous in ((18, empty), (19, schema)):
        folder = parent/'train/questions'/f'{n:03d}'
        s.save(folder/'result.json', {'previous_schema_sha256': s.digest(previous),
                                     'previous_functions_sha256': s.digest([])})
        s.save(folder/'schema_adopted.json', schema)
        s.save(folder/'functions_adopted.json', [])
        s.save(folder/'new_probes.json', [])
        s.save(folder/'diagnosis_final.json', diagnosis())
    questions = [{'context_id': 'context'}]*35
    sources = {'context': {'table': {'cells': [{'id': 'cell', 'raw_text': 'Teams'}]}, 'paragraphs': []}}
    monkeypatch.setattr(resume, 'load_inputs', lambda *_: (sources, questions, {}, None))
    return parent, schema


def test_resume_recovers_only_kernel_and_feedback_not_historical_scores(monkeypatch, tmp_path):
    parent, schema = parent_fixture(tmp_path, monkeypatch)
    _, state, remaining, hashes = resume.checkpoint(parent)
    assert state['schema'] == schema and state['completed_indices'] == [18, 19]
    assert remaining == [24, 27, 35] and set(hashes) == {'18', '19'}
    assert 'results' not in state and 'em' not in state and 'f1' not in state
    assert state['origins']['classes:Team']['first_round'] == 18
    assert state['material'] == {'cell': 'Teams'}


def test_resume_preserves_evidence_configuration_and_repair_budget(monkeypatch,tmp_path):
    from fibo_hybridqa import candidate_review_v6
    parent,_=parent_fixture(tmp_path,monkeypatch)
    old=json.loads((parent/'pilot_manifest.json').read_text())
    config={'enabled':True,'cache_dir':'fixture-cache','version':'fixture'}
    old.update(candidate_evidence=config,max_joint_repairs_per_question=3)
    s.save(parent/'pilot_manifest.json',old)
    monkeypatch.setattr(candidate_review_v6,'configuration',lambda _:deepcopy(config))
    monkeypatch.setattr(resume,'protocol',lambda: {})
    monkeypatch.setattr(resume,'model_roles',lambda: {})
    manifest,state=resume.prepare(tmp_path/'continued',parent)
    assert manifest['candidate_evidence']==config
    assert manifest['max_joint_repairs_per_question']==3
    assert manifest['remaining_indices']==[24,27,35]
    assert state['completed_indices']==[18,19]


def test_resume_refuses_broken_chain_and_gaps(monkeypatch, tmp_path):
    parent, _ = parent_fixture(tmp_path, monkeypatch)
    path = parent/'train/questions/019/result.json'; record = json.loads(path.read_text())
    record['previous_functions_sha256'] = 'tampered'; s.save(path, record)
    with pytest.raises(ValueError, match='Broken parent checkpoint chain'):
        resume.checkpoint(parent)
    record['previous_functions_sha256'] = s.digest([]); s.save(path, record)
    s.save(parent/'train/questions/027/result.json', record)
    with pytest.raises(ValueError, match='after an incomplete question'):
        resume.checkpoint(parent)


def test_resume_checks_parent_implementation_snapshot(monkeypatch, tmp_path):
    parent, _ = parent_fixture(tmp_path, monkeypatch)
    manifest = json.loads((parent/'pilot_manifest.json').read_text())
    s.save(parent/'implementation_snapshot/src/file.py', {'old': True})
    manifest['implementation_sha256'] = {'src/file.py': 'wrong_hash'}
    s.save(parent/'pilot_manifest.json', manifest)
    with pytest.raises(ValueError, match='Parent implementation snapshot changed'):
        resume.checkpoint(parent)


def test_continuation_audit_uses_inherited_definitions_as_baseline(tmp_path):
    from round_history_audit_v1 import RoundAudit
    schema, _ = fixture(); changed = deepcopy(schema)
    changed['classes'][0]['label'] = 'Updated team label'
    s.save(tmp_path/'initial_state.json', {'schema': schema, 'functions': [],
        'origins': {'classes:Team': {'first_round': 18}}})
    folder = tmp_path/'train/questions/024'
    for name, value in [('schema_draft.json', schema), ('schema_adopted.json', changed),
                        ('initial/functions.json', []), ('functions_adopted.json', []),
                        ('result.json', {'question_id': 'q24', 'initial': {'em': 0}, 'final': {'em': 0}})]:
        s.save(folder/name, value)
    audit = RoundAudit(tmp_path/'train'); audit.after(24); audit.verify()
    report = json.loads((tmp_path/'round_audit/024.json').read_text())
    assert report['stages']['draft_and_compose'] == []
    assert report['stages']['repair_adopted'][0]['first_introduced_round'] == 18
    assert report['stages']['repair_adopted'][0]['affects_earlier_definition']
