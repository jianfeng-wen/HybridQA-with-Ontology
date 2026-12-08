import sys
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import experiment_data_hybridqa_v1 as data
import run_hybridqa_function_v1 as driver
from fibo_hybridqa.hybridqa_data import sampled_source


def test_fixed_dataset_and_official_scoring():
    sources,questions,gold,metric=data.load_inputs('train')
    assert len(sources)==len(questions)==len(gold)==35
    assert all(r['kind']=='hybridqa' for r in gold.values())
    assert data.score({'answer':{'kind':'text','value':'The Arsenal!'}},{'kind':'hybridqa','answer_text':'Arsenal'},metric)['em']==1
    s,q,g,m=data.load_inputs('test');assert len(q)==15 and len(s)==15
    assert not set(sources)&set(s)


def test_draft_uses_declared_header_and_preserves_links():
    sources,questions,_,_=data.load_inputs()
    source=sources[questions[0]['context_id']]
    value=sampled_source(source)
    assert value['sampling']['sample_count']==3
    assert [r['row'] for r in value['column_header_rows']]==[0]
    assert all('links' in c for r in value['sample_rows'] for c in r['cells'])
    assert any('wiki_id' in p for p in value['paragraphs'])


def test_experiment_separate_from_tatqa_and_no_keys_in_metadata():
    assert data.EXPERIMENT.name=='hybridqa_football_35_15_v1'
    assert driver.PROMPTS.name=='function_pipeline_hybridqa_v1'
    assert data.model_roles()['judge']['model']=='qwen3.8-flash'
    assert 'key' not in str(data.model_roles()).lower()
    assert 'TAT-QA scale-aware scoring' in data.answer_contract()['benchmark']


def test_model_validation_failure_keeps_real_hybridqa_zero_score(monkeypatch,tmp_path):
    def fail(*args,**kwargs):raise ValueError('missing source link')
    monkeypatch.setattr(driver,'_evaluate',fail)
    _,_,_,metric=data.load_inputs()
    schema={'classes':[],'object_properties':[],'data_properties':[],'constraints':[]}
    result=driver.evaluate(None,{},tmp_path,{}, {},schema,[],{},
        {'kind':'hybridqa','answer_text':'Arsenal'},metric,tmp_path/'cache')
    assert result['metrics']['em']==0 and result['metrics']['f1']==0
    assert result['trace']['reason']=='build_or_evaluation_validation_failed'


def test_protocol_hashes_dataset_adapter_and_unit_prompt():
    protocol=driver.inference_protocol()
    paths={Path(p).as_posix() for p in protocol['code_sha256']}
    assert 'src/fibo_hybridqa/hybridqa_data.py' in paths
    assert 'src/fibo_hybridqa/source_units_hybridqa_v1.py' in paths
    assert 'scripts/experiment_data_hybridqa_v1.py' in paths
    assert set(protocol['prompts'])=={'build','units','agent'}


def test_parallel_frozen_questions_have_separate_sources_clients_and_caches(monkeypatch,tmp_path):
    import run_hybridqa_frozen_v1 as frozen
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    barrier=Barrier(2);seen=[]
    class Client:
        def __init__(self,env):self.env=dict(env)
        def close(self):pass
    monkeypatch.setattr(frozen,'ModelClient',Client)
    monkeypatch.setattr(frozen,'role_environment',lambda role:{'model':'fake'})
    monkeypatch.setattr(frozen,'export_graph',lambda *args:None)
    def build(client,prompt,source,schema,cache):
        client.env['source_marker']=source['context_id']
        seen.append((id(client),id(schema),str(cache)))
        barrier.wait(timeout=5)
        assert client.env['source_marker']==source['context_id']
        return {'entities':[{'id':'N','class_id':'X','label':source['context_id'],'evidence':[]}],
            'object_facts':[],'data_facts':[]},'key',{}
    def agent(client,prompt,question,schema,graph,cache,functions):
        assert question=='question for '+client.env['source_marker']
        assert graph['entities'][0]['label']==client.env['source_marker']
        return {'events':[],'answer':{'kind':'text','value':graph['entities'][0]['label']},'abstained':False}
    monkeypatch.setattr(frozen,'build_graph',build);monkeypatch.setattr(frozen,'run_agent',agent)
    schema={'classes':[],'object_properties':[],'data_properties':[],'constraints':[]};functions=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(frozen.answer_one,n,{'context_id':cid,'question':'question for '+cid},
            {'context_id':cid},schema,functions,{'build':'','agent':''},tmp_path) for n,cid in [(1,'A'),(2,'B')]]
        answers=[f.result()['answer']['value'] for f in futures]
    assert answers==['A','B']
    assert len({v[0] for v in seen})==len({v[1] for v in seen})==len({v[2] for v in seen})==2
    assert schema=={'classes':[],'object_properties':[],'data_properties':[],'constraints':[]} and functions==[]
