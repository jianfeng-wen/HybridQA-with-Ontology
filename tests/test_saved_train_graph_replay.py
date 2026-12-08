import json
from pathlib import Path
import sys
import pytest
from fibo_hybridqa import sequential_schema_v4 as s

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import replay_saved_train_graphs_v1 as replay


def setup_worker(monkeypatch,tmp_path):
    class Client:
        def __init__(self,env):pass
        def close(self):pass
    monkeypatch.setattr(replay,'ModelClient',Client)
    monkeypatch.setattr(replay,'role_environment',lambda role:{})
    def forbidden(*a,**k):raise AssertionError('Build/scoring must not occur in worker')
    monkeypatch.setattr(replay.driver,'build_graph',forbidden)
    monkeypatch.setattr(replay,'score',forbidden)
    graph={'context_id':'ctx','schema_sha256':'training-S',
        'entities':[{'id':'old-id','class_id':'OldClass','label':'name','evidence':[{'source_id':'cell','quote':'name'}]}],
        'object_facts':[],'data_facts':[],'issues':[]}
    path=tmp_path/'input.json';s.save(path,graph)
    return graph,path,s.Schema().model_dump()


def test_worker_reuses_exact_graph_and_final_kernel_without_build_or_gold(monkeypatch,tmp_path):
    graph,path,schema=setup_worker(monkeypatch,tmp_path)
    def agent(client,prompt,query,sc,g,cache,functions):
        assert query=='question' and sc==schema and g==graph and g['schema_sha256']=='training-S'
        assert cache==tmp_path/'out/questions/001/cache'
        return {'events':[],'answer':None,'abstained':True,'support':[]}
    monkeypatch.setattr(replay.driver,'run_agent',agent)
    before=path.read_bytes()
    replay.answer_one(1,{'id':'q','context_id':'ctx','question':'question'},path,schema,[],'prompt',tmp_path/'out')
    assert path.read_bytes()==before
    audit=json.loads((tmp_path/'out/questions/001/input_audit.json').read_text(encoding='utf8'))
    assert not audit['build_called'] and not audit['gold_passed_to_agent'] and not audit['graph_modified']
    assert audit['graph_training_schema_sha256']=='training-S' and audit['agent_schema_sha256']==s.digest(schema)


def test_incompatible_old_graph_is_recorded_and_not_repaired():
    graph={'entities':[{'id':'E','class_id':'OldClass','label':'name','evidence':[{'source_id':'cell','quote':'name'}]}],
        'object_facts':[],'data_facts':[],'issues':[]}
    before=s.digest(graph);result=replay.compatibility(graph,s.Schema().model_dump(),{'cell':'name'})
    assert result['status']=='issues' and result['unknown_classes']==['OldClass']
    assert not result['blocks_agent'] and not result['graph_modified'] and before==s.digest(graph)


def test_worker_detects_in_memory_graph_mutation(monkeypatch,tmp_path):
    graph,path,schema=setup_worker(monkeypatch,tmp_path)
    def agent(client,prompt,query,sc,g,cache,functions):
        g['entities'].clear()
        return {'events':[],'answer':None,'abstained':True,'support':[]}
    monkeypatch.setattr(replay.driver,'run_agent',agent)
    with pytest.raises(RuntimeError,match='Immutable'):
        replay.answer_one(1,{'id':'q','context_id':'ctx','question':'question'},path,schema,[],'prompt',tmp_path/'out')
    assert replay.read(path)==graph


def test_worker_rejects_another_questions_context(monkeypatch,tmp_path):
    graph,path,schema=setup_worker(monkeypatch,tmp_path)
    with pytest.raises(ValueError,match='Cross-question'):
        replay.answer_one(1,{'id':'q','context_id':'another','question':'question'},path,schema,[],'prompt',tmp_path/'out')
