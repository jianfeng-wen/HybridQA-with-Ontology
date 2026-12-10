from pathlib import Path
import sys
import pytest
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import source_units_hybridqa_v6 as build
from fibo_hybridqa.requirements_v6 import Repair

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import evaluate_schema_generalization_v6 as frozen


def test_repair_cannot_request_instance_graph_patches():
    assert 'graph_feedback' not in Repair.model_fields
    with pytest.raises(ValueError):
        Repair.model_validate({'schema_patch':{'rationale':'keep'},'function_patch':{'rationale':'keep'},
            'requirement_coverage':[],'graph_feedback':['insert target answer']})


def test_build_requests_contain_only_source_schema_and_source_units(monkeypatch,tmp_path):
    seen=[]
    monkeypatch.setattr(build,'unit_inputs',lambda _:[])
    def invoke(client,prompt,payload,model,validator,cache):
        seen.append(payload)
        if len(seen)==1:return {'units':[],'bindings':[]},'units'
        return {'entities':[],'object_facts':[],'data_facts':[],'quarantined':[],'unit_resolution_issues':[]},'graph'
    monkeypatch.setattr(s,'invoke',invoke)
    from fibo_hybridqa import graph_bindings_v4
    monkeypatch.setattr(graph_bindings_v4,'binding_issues',lambda *a:[])
    build.build_graph(None,'prompt',{'context_id':'source'},{},tmp_path)
    assert set(seen[0])=={'source','numeric_cells'}
    assert set(seen[1])=={'source','schema','source_units','source_cell_unit_bindings'}


def test_holdout_rejects_seen_questions_and_seen_corpora(monkeypatch,tmp_path):
    source=lambda url:{'table':{'url':url}}
    sources={'a':source('https://w/wiki/A'),'b':source('https://w/wiki/B'),'c':source('https://w/wiki/A')}
    questions=[{'context_id':c} for c in ('a','b','c')]
    monkeypatch.setattr(frozen,'load_inputs',lambda split:(sources,questions,{},{}))
    s.save(tmp_path/'manifest.json',{'build_policy':'schema_source_only_v2','indices':[1]})
    s.save(tmp_path/'summary.json',{'status':'completed'})
    assert frozen.select_holdout(tmp_path,'train',[2])[-1]==[1]
    with pytest.raises(ValueError,match='participated'):frozen.select_holdout(tmp_path,'train',[1])
    with pytest.raises(ValueError,match='overlaps'):frozen.select_holdout(tmp_path,'train',[3])


def test_frozen_execution_does_not_pass_gold_or_repair_kernel(monkeypatch,tmp_path):
    train=tmp_path/'train';out=tmp_path/'evaluation'
    schema={'classes':[]};functions=[]
    s.save(train/'manifest.json',{'build_policy':'schema_source_only_v2','indices':[1]})
    s.save(train/'summary.json',{'status':'completed'})
    s.save(train/'schema_final.json',schema);s.save(train/'functions_final.json',functions)
    sources={'a':{'table':{'url':'https://w/wiki/A'}},'b':{'table':{'url':'https://w/wiki/B'}}}
    questions=[{'id':'a','context_id':'a'},{'id':'b','context_id':'b'}]
    gold={'b':{'answer_text':'SECRET_LABEL'}}
    monkeypatch.setattr(frozen,'load_inputs',lambda split:(sources,questions,gold,{}))
    monkeypatch.setattr(frozen.driver,'inference_protocol',lambda:{})
    monkeypatch.setattr(frozen.driver,'prompts',lambda:{})
    def answer(*args):
        assert 'SECRET_LABEL' not in repr(args)
        assert args[3]==schema and args[4]==functions
        return {'answer':None,'abstained':True}
    monkeypatch.setattr(frozen,'answer_one',answer)
    monkeypatch.setattr(frozen,'score',lambda *a:{'em':0,'f1':0})
    frozen.run(train,out,'train',[2])
    assert frozen.read(out/'summary.json')['status']=='completed'
    assert frozen.read(train/'schema_final.json')==schema
