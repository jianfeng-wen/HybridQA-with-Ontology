from copy import deepcopy
from pathlib import Path
import sys
import pytest
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v1 import check_proposal,exercise,select_catalog
from fibo_hybridqa.paper_function_agent_v1 import run_agent
from fibo_hybridqa.paper_acceptance_v1 import acceptance_gate
from test_requirements_v2 import fixture

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_hybridqa_function_v5 as driver


def tools():
    schema,_,make_graph=fixture();graph=make_graph('P1',109,'Bibo')
    common={'evidence':[{'source_id':'cell','quote':'Player'}],'answer_ready':False,
            'schema_dependencies':['Player','goals','nickname'],'semantic_task':'lookup'}
    first=s.FunctionDef.model_validate({**common,'id':'listPlayers','label':'List players','description':'Return player IDs',
        'parameters':[],'steps':[{'id':'players','operator':'lookup_entities','arguments':{'entity_types':['Player']}},
            {'id':'ids','operator':'select_ids','arguments':{'items':{'$step':'players'}}}],
        'output_step':'ids','output_kind':'list'}).model_dump()
    second=s.FunctionDef.model_validate({**common,'id':'playerNicknames','label':'Player nicknames','description':'Return a player nickname list',
        'parameters':[{'name':'player','kind':'entity','class_id':'Player','description':'Player from a previous lookup'}],
        'steps':[{'id':'player','operator':'lookup_entities','arguments':{'entity_ids':[{'$param':'player'}]}},
            {'id':'rows','operator':'project_properties','arguments':{'entities':{'$step':'player'},'property_names':['nickname']}},
            {'id':'names','operator':'column_values','arguments':{'items':{'$step':'rows'},'field':'nickname'}}],
        'output_step':'names','output_kind':'list'}).model_dump()
    # Step IDs cannot shadow parameter names.
    second['steps'][0]['id']='selected';second['steps'][1]['arguments']['entities']={'$step':'selected'}
    proposal={'upsert':[first,second],'remove_ids':[],'tests':[
        {'function_id':first['id'],'arguments':{},'purpose':'Execute helper','answers_question':False},
        {'function_id':second['id'],'arguments':{'player':'P1'},'purpose':'Execute helper','answers_question':False}],
        'rationale':'Reusable helper catalog'}
    return schema,graph,proposal


def validated(tmp_path):
    schema,graph,proposal=tools();material={'cell':'Player'}
    check_proposal([],proposal,schema,material,graph)
    library,tests=s.patch_functions([],proposal,schema,material)
    records=exercise(None,'What is the nickname?',schema,graph,library,tests,tmp_path)
    catalog,report=select_catalog([],proposal,library,records,schema,material)
    return schema,graph,proposal,records,catalog,report


def actions(monkeypatch,items,seen=None):
    it=iter(items)
    def invoke(client,prompt,payload,model,validator,cache):
        assert 'gold' not in payload and 'training_reference' not in payload
        if seen is not None:seen.append(payload)
        return model.model_validate(next(it)).model_dump(),'key'
    monkeypatch.setattr(s,'invoke',invoke)


def test_executable_helpers_without_full_query_tests_enter_catalog(tmp_path):
    _,_,_,records,catalog,report=validated(tmp_path)
    assert len(catalog)==2 and all(not f['answer_ready'] for f in catalog)
    assert all(t['status']=='passed' and 'semantic_status' not in t and 'semantic_metrics' not in t for t in records)
    assert report['uses_gold'] is report['uses_em_f1'] is report['requires_answer_ready'] is False


def test_each_new_function_requires_test_but_no_query_slot_required():
    schema,graph,proposal=tools();check_proposal([],proposal,schema,{'cell':'Player'},graph)
    proposal['tests']=proposal['tests'][:1]
    with pytest.raises(ValueError,match='Every added/modified'):check_proposal([],proposal,schema,{'cell':'Player'})


def test_failed_candidate_does_not_overwrite_previously_validated_tool(tmp_path):
    schema,graph,proposal,_,catalog,_=validated(tmp_path)
    change=deepcopy(proposal);change['upsert']=[deepcopy(catalog[1])]
    # Select by ID because the catalog order is deterministic.
    old=next(f for f in catalog if f['id']=='playerNicknames')
    change['upsert']=[{**deepcopy(old),'description':'Modified candidate'}]
    change['tests']=[{'function_id':'playerNicknames','arguments':{'player':'Absent'},'purpose':'Bad execution fixture','answers_question':False}]
    library,tests=s.patch_functions(catalog,change,schema,{'cell':'Player'})
    records=exercise(None,'q',schema,graph,library,tests,tmp_path)
    after,report=select_catalog(catalog,change,library,records,schema,{'cell':'Player'})
    assert next(f for f in after if f['id']=='playerNicknames')==old
    assert report['pending_upsert_ids']==['playerNicknames']


def test_react_chains_helpers_and_finishes_without_answer_ready(monkeypatch,tmp_path):
    schema,graph,_,_,catalog,_=validated(tmp_path);before=s.digest([schema,catalog]);seen=[]
    actions(monkeypatch,[{'action':'call_function','function_id':'listPlayers'},
        {'action':'call_function','function_id':'playerNicknames','arguments':{'player':{'$result':'result1','path':[0]}}},
        {'action':'finish','support_result_ids':['result2'],'answer':{'kind':'text','value':'Bibo'}}],seen)
    result=run_agent(None,'prompt','What is the nickname?',schema,graph,tmp_path,functions=catalog)
    assert result['answer']['value']=='Bibo' and not result['abstained']
    assert result['events'][1]['observation']['parameter_extraction']['result_bindings'][0]['source_result_id']=='result1'
    assert len(seen[0]['functions'])==2 and s.digest([schema,catalog])==before


def test_invented_argument_and_unsupported_finish_are_rejected(monkeypatch,tmp_path):
    schema,graph,_,_,catalog,_=validated(tmp_path)
    actions(monkeypatch,[{'action':'call_function','function_id':'playerNicknames','arguments':{'player':'P1'}},
        {'action':'call_function','function_id':'listPlayers'},
        {'action':'finish','support_result_ids':['result2'],'answer':{'kind':'text','value':'Invented nickname'}},
        {'action':'abstain'}])
    result=run_agent(None,'prompt','q',schema,graph,tmp_path,functions=catalog)
    assert result['events'][0]['observation']['error_type']=='ARGUMENT_SOURCE'
    assert result['events'][2]['observation']['error_type']=='ANSWER_EVIDENCE' and result['abstained']


def test_wrong_task_answer_is_scored_after_agent_but_catalog_remains(monkeypatch,tmp_path):
    schema,graph,proposal=tools();order=[]
    monkeypatch.setattr(driver,'build_graph',lambda *a,**k:(graph,'key',{}))
    monkeypatch.setattr(driver,'export_graph',lambda *a:None)
    def invoke(client,prompt,payload,model,validator,cache):
        assert 'gold' not in payload and 'training_reference' not in payload
        return validator(proposal),'key'
    monkeypatch.setattr(s,'invoke',invoke)
    def agent(*a,**k):
        order.append('Agent');assert len(k['functions'])==2
        return {'events':[],'answer':{'kind':'text','value':'Bibo'},'abstained':False}
    monkeypatch.setattr(driver,'run_agent',agent)
    old_score=driver.score
    def score(*a,**k):order.append('Eval');return old_score(*a,**k)
    monkeypatch.setattr(driver,'score',score)
    from experiment_data_hybridqa_v1 import load_inputs
    _,_,_,metric=load_inputs()
    result=driver._evaluate(None,{'build':'','compose':'','agent':''},tmp_path,{'question':'q'},
        {'context_id':'fixture'},schema,[],{'cell':'Player'},{'kind':'hybridqa','answer_text':'Different answer'},metric,tmp_path/'cache')
    assert result['metrics']['em']==0 and len(result['functions'])==2 and order==['Agent','Eval']
    assert 'semantic_metrics' not in (tmp_path/'function_tests.json').read_text(encoding='utf-8')


def test_adoption_and_replay_do_not_lock_old_answers(tmp_path):
    schema,graph,_,_,catalog,_=validated(tmp_path)
    gate=acceptance_gate(schema,schema,graph,{'constraint_issues':[{'code':'missing'}]},
        {'em':1},{'em':0},[],[{'old_execution':'failed'}],True)
    assert gate['function_status']=='adopted' and gate['uses_em_f1'] is False
    fn=next(f for f in catalog if f['id']=='listPlayers')
    probes=[{'question_id':'q','function_id':fn['id'],'arguments':{},'graph':graph,'value':'Previously wrong answer'}]
    assert driver.replay_probes(schema,catalog,probes)==[]


def test_literal_query_arguments_are_reextracted_not_trusted(monkeypatch,tmp_path):
    import fibo_hybridqa.paper_function_agent_v1 as agent
    schema,fn,make_graph=fixture();graph=make_graph('P1',109,'Bibo');seen=[]
    def extract(client,question,function,sc,g,cache):
        seen.append(question);return {'goals':109},{'slots':{'goals':{'value':109,'evidence':'109'}}}
    monkeypatch.setattr(agent,'extract_arguments',extract)
    args,proof=agent.bind_arguments(None,'109 goals',fn,schema,graph,tmp_path,{'goals':109},{})
    assert args=={'goals':109} and proof['verified_query_suggestions']=={'goals':109} and seen
    with pytest.raises(ValueError,match='disagrees'):
        agent.bind_arguments(None,'109 goals',fn,schema,graph,tmp_path,{'goals':999},{})
