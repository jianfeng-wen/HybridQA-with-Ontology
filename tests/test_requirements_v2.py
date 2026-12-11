from copy import deepcopy
from pathlib import Path
import sys
import pytest
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.requirements_v2 import (validate_requirements, validate_draft,
    coverage_report, validate_portability, analyze)
from fibo_hybridqa.requirements_v6 import validate_with_evidence_feedback

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import run_hybridqa_function_v2 as driver


def requirements():
    return {'task_scope':'Find a player nickname by goal count','answer_kind':'text',
        'needs':[{'id':'N1','kind':'entity','description':'player','required':True,
                  'evidence':[{'source_id':'cell','quote':'Player'}]}],
        'query_slots':[{'name':'goals','kind':'number','query_quote':'109','description':'goal count'}],
        'reasoning_pattern':'select player by goals, project nickname','limitations':[]}


def test_requirement_evidence_and_query_slots_are_grounded():
    r=requirements()
    assert validate_requirements(r,'Who scored 109 goals?',{'cell':'Player goals nickname'})==r
    with pytest.raises(ValueError,match='original substring'):
        validate_requirements(r,'Who scored 109 goals?',{'cell':'Club'})
    with pytest.raises(ValueError,match='original question'):
        validate_requirements(r,'Who scored 110 goals?',{'cell':'Player'})
    r['needs'].append(deepcopy(r['needs'][0]))
    with pytest.raises(ValueError,match='unique'):validate_requirements(r,'109',{'cell':'Player'})


def test_unique_exact_quote_corrects_typoed_source_id_but_rejects_ambiguous_quote():
    r=requirements();r['needs'][0]['evidence'][0]['source_id']='cell-typo'
    rows=[]
    checked=validate_with_evidence_feedback(r,'Who scored 109 goals?',{'cell':'Player goals nickname'},rows)
    assert checked['needs'][0]['evidence'][0]['source_id']=='cell'
    assert rows[0]['requested_source_id']=='cell-typo' and rows[0]['effective_source_id']=='cell'
    r=requirements();r['needs'][0]['evidence'][0]['source_id']='cell-typo'
    with pytest.raises(ValueError,match='multiple sources'):
        validate_with_evidence_feedback(r,'Who scored 109 goals?',{'a':'Player','b':'Player'},[])


def test_coverage_rejects_missing_wrong_kind_and_false_completeness():
    r=requirements(); schema=s.Schema().model_dump()
    coverage=[{'requirement_id':'N1','status':'covered','schema_ids':['Player'],'reason':'player type'}]
    assert not coverage_report(r,schema,coverage)['all_required_covered']
    schema['data_properties']=[{'id':'Player'}]
    assert coverage_report(r,schema,coverage)['checks'][0]['status']=='invalid_binding'
    schema['classes']=[{'id':'Player'}];schema['data_properties']=[]
    report=coverage_report(r,schema,coverage)
    assert report['all_required_covered'] and not report['semantics_verified']
    coverage[0].update(status='unsupported',schema_ids=[],reason='No source definition')
    assert not coverage_report(r,schema,coverage)['all_required_covered']
    with pytest.raises(ValueError,match='exactly once'):coverage_report(r,schema,[])


def fixture():
    ev=[{'source_id':'cell','quote':'Player'}]
    schema={'classes':[{'id':'Player','label':'Player','description':'Person who plays',
                        'evidence':ev,'origin':'modeling_inference','parents':[],'primary_key':[]}],
        'object_properties':[], 'data_properties':[], 'constraints':[]}
    for prop,dt in [('goals','integer'),('nickname','string')]:
        schema['data_properties'].append({'id':prop,'label':prop,'description':prop,'domain':'Player',
            'datatype':dt,'numeric_role':'scalar' if dt=='integer' else 'unspecified',
            'period_path':[],'comparison_keys':[],'evidence':ev,'origin':'modeling_inference'})
    fn=s.FunctionDef.model_validate({'id':'nicknameByGoalCount','label':'Nickname by goals',
        'description':'Select a player by supplied goal count and return the nickname', 'evidence':ev,
        'parameters':[{'name':'goals','kind':'number','description':'goal count',
                       'slot':{'type':'number','description':'Explicit goal count in question'}}],
        'steps':[{'id':'players','operator':'lookup_entities','arguments':{
            'entity_types':['Player'],'property_filters':{'goals':{'$param':'goals'}}}},
            {'id':'names','operator':'project_properties','arguments':{'entities':{'$step':'players'},'property_names':['nickname']}},
            {'id':'answer','operator':'select_value','arguments':{'items':{'$step':'names'},'field':'nickname'}}],
        'output_step':'answer','output_kind':'text','schema_dependencies':['Player','goals','nickname']}).model_dump()
    def graph(identifier,goals,nickname):
        return {'entities':[{'id':identifier,'class_id':'Player','label':nickname,'evidence':ev}],
            'object_facts':[],'data_facts':[
                {'id':identifier+'_goals','subject':identifier,'predicate':'goals','value':str(goals),'evidence':ev,
                 'unit':{'kind':'scalar','unit':'scalar','multiplier':'1','evidence':[]}},
                {'id':identifier+'_nickname','subject':identifier,'predicate':'nickname','value':nickname,'evidence':ev,'unit':None}]}
    return schema,fn,graph


def test_same_composed_program_executes_on_different_graphs_and_selectors():
    schema,fn,make_graph=fixture()
    proposal={'upsert':[fn],'remove_ids':[],'tests':[],'rationale':'Reusable pattern'}
    s.patch_functions([],proposal,schema,{'cell':'Player'})
    for identifier,goals,nickname in [('First',109,'Bibo'),('DifferentID',42,'Other nickname')]:
        graph=make_graph(identifier,goals,nickname)
        validate_portability(proposal,graph)
        result=s.run_function(fn,{'goals':goals},schema,graph)
        assert result['value']==nickname


@pytest.mark.parametrize('mutation', ['constant','graph_id','unused','enum','default','top_k'])
def test_question_specific_programs_are_rejected(mutation):
    _,fn,g=fixture();graph=g('P1',109,'Bibo')
    if mutation=='constant':fn['steps'][0]['arguments']['property_filters']['goals']=109
    elif mutation=='graph_id':fn['steps'][0]['arguments']['entity_ids']=['P1']
    elif mutation=='unused':fn['parameters'].append({**fn['parameters'][0],'name':'unused'})
    elif mutation=='enum':fn['parameters'][0]['slot']['enum']=[109]
    elif mutation=='default':fn['parameters'][0].update(required=False,default=109)
    elif mutation=='top_k':fn['steps'][0]['arguments']['top_k']=1
    with pytest.raises(ValueError,match='portability'):
        validate_portability({'upsert':[fn]},graph)


def test_requirements_stage_payload_has_no_gold_and_keeps_sampling(monkeypatch,tmp_path):
    from experiment_data_hybridqa_v1 import load_inputs
    sources,questions,_,_=load_inputs();q=questions[0];seen={}
    def invoke(client,prompt,payload,model,validator,cache):
        seen.update(payload)
        return {},'key'
    monkeypatch.setattr(s,'invoke',invoke)
    analyze(None,'prompt','T',q['question'],sources[q['context_id']],tmp_path)
    assert set(seen)=={'task_description','round_sample'}
    sample=seen['round_sample']['sampled_source']
    assert sample['sampling']['sample_count']==3 and sample['row_headers'] and sample['paragraphs']
    assert driver.EXPERIMENT.name=='hybridqa_football_requirements_v2'
    assert 'requirements' in driver.prompts()


def test_draft_coverage_validation_uses_resulting_schema():
    schema,_,_=fixture()
    patch={k+'_upsert':v for k,v in schema.items()}
    patch.update(remove_ids=[],rationale='Model current requirement')
    result=validate_draft({'schema_patch':patch,'coverage':[{'requirement_id':'N1',
        'status':'covered','schema_ids':['Player'],'reason':'Reusable person class'}]},
        s.Schema().model_dump(),requirements(),{'cell':'Player'})
    assert result['coverage'][0]['schema_ids']==['Player']


def test_evaluation_forwards_requirements_to_composition_and_schema_to_agent(monkeypatch,tmp_path):
    schema,fn,make_graph=fixture();graph=make_graph('P1',109,'Bibo');r=requirements()
    proposal={'upsert':[fn],'remove_ids':[],'tests':[{'function_id':fn['id'],'arguments':None,
        'purpose':'Full question execution','answers_question':True}],'rationale':'Reusable nickname lookup'}
    monkeypatch.setattr(driver,'build_graph',lambda *a,**k:(graph,'key',{}))
    monkeypatch.setattr(driver,'export_graph',lambda *a:None)
    seen={}
    def invoke(client,prompt,payload,model,validator,cache):
        assert payload['requirements']==r
        assert 'gold' not in payload and 'training_reference' not in payload
        seen['compose']=True
        return validator(proposal),'key'
    monkeypatch.setattr(s,'invoke',invoke)
    monkeypatch.setattr(driver,'call_from_question',lambda c,q,f,sc,g,cache:(
        s.run_function(f,{'goals':109},sc,g),{'arguments':{'goals':109}}))
    def agent(c,p,q,sc,g,cache,functions):
        assert sc==schema and g==graph and functions[0]['id']==fn['id']
        seen['agent']=True
        return {'answer':{'kind':'text','value':'Bibo'},'abstained':False,'events':[]}
    monkeypatch.setattr(driver,'run_agent',agent)
    from experiment_data_hybridqa_v1 import load_inputs
    _,_,_,metric=load_inputs()
    result=driver._evaluate(None,{'build':'','compose':'','agent':''},tmp_path,
        {'question':'Who scored 109 goals?'},{'context_id':'fixture'},schema,[],{'cell':'Player'},
        {'kind':'hybridqa','answer_text':'Bibo'},metric,tmp_path/'cache',requirements=r)
    assert result['metrics']['em']==1 and seen=={'compose':True,'agent':True}
