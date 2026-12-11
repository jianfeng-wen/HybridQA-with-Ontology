from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import sys
import pytest
from fibo_hybridqa import sequential_schema_v4 as s

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_hybridqa_frozen_v6 as frozen
import freeze_hybridqa_v6 as freeze
import run_hybridqa_function_v6 as driver


def test_requirement_evidence_feedback_preserves_exact_quote_contract():
    from fibo_hybridqa.requirements_v6 import validate_with_evidence_feedback
    bad={'needs':[{'id':'N','evidence':[{'source_id':'cell','quote':'FC Lusitanos'}]}]}
    with pytest.raises(ValueError,match='exact_original') as exc:
        validate_with_evidence_feedback(bad,'question',{'cell':'Lusitanos'})
    assert "rejected_quote='FC Lusitanos'" in str(exc.value)
    assert "exact_original='Lusitanos'" in str(exc.value)


def test_judge_reference_feedback_names_bad_and_real_keys():
    from run_hybridqa_function_v6 import validate_execution_references
    value={'issues':[{'execution_refs':['invented-step']}]}
    with pytest.raises(ValueError,match='invented-step') as exc:
        validate_execution_references(value,{'constraint_issues':[],'test:0':{}})
    assert 'constraint_issues' in str(exc.value) and 'test:0' in str(exc.value)
    valid={'issues':[{'execution_refs':['constraint_issues']}]}
    assert validate_execution_references(valid,{'constraint_issues':[]}) is valid


def test_frozen_workers_isolate_source_client_schema_and_cache(monkeypatch,tmp_path):
    barrier=Barrier(2);seen=[]
    class Client:
        def __init__(self,env):self.env=dict(env)
        def close(self):pass
    monkeypatch.setattr(frozen,'ModelClient',Client)
    monkeypatch.setattr(frozen,'role_environment',lambda r:{'model':'fake'})
    monkeypatch.setattr(frozen.driver,'export_graph',lambda *a:None)
    def build(client,prompt,source,schema,cache):
        client.env['owner']=source['context_id'];seen.append((id(client),id(source),id(schema),str(cache)))
        barrier.wait(timeout=5)
        assert client.env['owner']==source['context_id']
        return {'entities':[{'id':'E','class_id':'X','label':source['context_id'],'evidence':[]}],
            'object_facts':[],'data_facts':[]},'key',{}
    def agent(client,prompt,query,schema,graph,cache,functions):
        assert query=='query '+client.env['owner']
        assert graph['entities'][0]['label']==client.env['owner']
        return {'events':[],'answer':{'kind':'text','value':client.env['owner']},'abstained':False}
    monkeypatch.setattr(frozen.driver,'build_graph',build);monkeypatch.setattr(frozen.driver,'run_agent',agent)
    schema=s.Schema().model_dump();functions=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks=[pool.submit(frozen.answer_one,n,{'question':'query '+cid,'context_id':cid},
            {'context_id':cid},schema,functions,{'build':'','agent':''},tmp_path) for n,cid in [(1,'A'),(2,'B')]]
        values=[f.result()['answer']['value'] for f in tasks]
    assert values==['A','B']
    assert all(len({row[i] for row in seen})==2 for i in range(4))
    assert schema==s.Schema().model_dump() and functions==[]


def test_frozen_runner_requires_reviewed_matching_kernel(tmp_path):
    s.save(tmp_path/'freeze_readiness.json',{'status':'unresolved'})
    with pytest.raises(ValueError,match='unresolved'):frozen.run('replay',tmp_path,1)
    schema=s.Schema().model_dump()
    s.save(tmp_path/'train/summary.json',{'status':'completed','completed':35})
    s.save(tmp_path/'train/schema_final.json',schema);s.save(tmp_path/'train/functions_final.json',[])
    s.save(tmp_path/'freeze_readiness.json',{'status':'ready','schema_sha256':'changed','functions_sha256':s.digest([])})
    with pytest.raises(ValueError,match='Reviewed kernel changed'):frozen.run('replay',tmp_path,1)


def test_freeze_does_not_accept_changed_reviewed_training_files(tmp_path):
    s.save(tmp_path/'train/summary.json',{'status':'completed','completed':35})
    s.save(tmp_path/'train/functions_final.json',[])
    s.save(tmp_path/'runtime_review.json',{'status':'reviewed','unresolved':[],
        'guarded_artifacts_sha256':{'functions_final.json':'old_hash'}})
    with pytest.raises(ValueError,match='Reviewed artifact changed'):freeze.run(tmp_path)


def test_training_readiness_requires_complete_registry_and_review():
    summary = {
        "status": "completed",
        "freeze_ready": True,
        "runtime_incidents": [],
        "ontology_review_passed": False,
    }
    value = driver.finalize_training_readiness(
        summary, [{"id": "f"}], {"status": "incomplete"}
    )
    assert value["legacy_function_ready"] is True
    assert value["diagnostic_ready"] is True
    assert value["freeze_ready"] is False

    value = driver.finalize_training_readiness(
        {**summary, "ontology_review_passed": True},
        [{"id": "f"}],
        {"status": "complete"},
    )
    assert value["freeze_ready"] is True


def frozen_audit_fixture(monkeypatch,tmp_path):
    import finalize_hybridqa_experiment_v6 as finalizer
    from test_requirements_v2 import fixture
    schema,fn,make=fixture();graph=make('P1',109,'Bibo');graph.update(context_id='ctx',schema_sha256=s.digest(schema))
    source={'context_id':'ctx','table':{'cells':[{'id':'cell','raw_text':'Player'}]},'paragraphs':[]}
    q={'id':'q','context_id':'ctx','question':'Nickname of the player with 109 goals?'}
    monkeypatch.setattr(finalizer,'load_inputs',lambda split:({'ctx':source},[q],{'q':{'answer_text':'Bibo'}},None))
    run=tmp_path/'test';folder=run/'questions/001'
    result=s.run_function(fn,{'goals':109},schema,graph)
    trace={'events':[{'action':{'action':'call_function','function_id':fn['id']},
        'schema_sha256':s.digest(schema),'function_library_sha256':s.digest([fn]),
        'observation':{'result_id':'result1',**result}}],
        'answer':{'kind':'text','value':'Bibo'},'abstained':False,'support':result['fact_ids'],'support_result_ids':['result1']}
    for path,value in [(run/'schema_frozen.json',schema),(run/'functions_frozen.json',[fn]),
        (run/'manifest.json',{'schema_sha256':s.digest(schema),'functions_sha256':s.digest([fn])}),
        (folder/'graph.json',graph),(folder/'agent_trace.json',trace),
        (folder/'result.json',{'metrics':{'em':1,'f1':1,'answer':trace['answer']}})]:s.save(path,value)
    return finalizer,folder


def test_final_audit_supports_new_result_references_and_exports_cypher(monkeypatch,tmp_path):
    finalizer,_=frozen_audit_fixture(monkeypatch,tmp_path)
    rows,audit=finalizer.collect(tmp_path,'test_final','test')
    assert rows[0]['metrics']['em']==1 and audit['audit_status']=='passed'
    assert (tmp_path/'cypher/test_final/all_graphs.cypher').exists()


def test_final_audit_rejects_unobserved_answer(monkeypatch,tmp_path):
    finalizer,folder=frozen_audit_fixture(monkeypatch,tmp_path)
    trace=__import__('json').loads((folder/'agent_trace.json').read_text(encoding='utf-8'))
    trace['answer']['value']='Invented';s.save(folder/'agent_trace.json',trace)
    with pytest.raises(ValueError,match='Final answer'):finalizer.collect(tmp_path,'test_final','test')
