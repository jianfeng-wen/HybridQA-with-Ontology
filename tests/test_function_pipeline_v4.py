from copy import deepcopy
from types import SimpleNamespace
import json
import pytest
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import operator_contracts as c
from fibo_hybridqa.frozen_function_agent import run_agent,extract_arguments,FunctionAction
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.judge_v4 import acceptance_gate,routes


def test_reported_numeric_formatting_preserves_magnitude_and_evidence():
    from fibo_hybridqa.source_units_v4 import expand_graph,number
    schema,graph,_=fixture()
    fact=graph['data_facts'][0]
    fact.update(value='1,234.50',unit_ref='money')
    fact['evidence']=[{'source_id':'cell','quote':'1,234.50'}]
    graph['data_facts']=[fact]
    source={'table':{'cells':[{'id':'cell','raw_text':'1,234.50'}]},
            'paragraphs':[{'id':'source','text':'in millions'}]}
    context={'units':[{'id':'money',**fact['unit']}],
             'bindings':[{'unit_id':'money','cell_aliases':['c0']}]}
    result=expand_graph(graph,source,schema,context)
    assert not result['quarantined']
    assert result['data_facts'][0]['value']=='1234.50'
    assert result['data_facts'][0]['evidence']==fact['evidence']
    assert result['data_facts'][0]['unit']['multiplier']=='1000000'
    assert str(number('(2,500)'))=='-2500'
    assert number('1,2') is None


def fixture():
    ev=[{'source_id':'source','quote':'in millions'}]
    def element(id):return {'id':id,'label':id,'description':'source','origin':'modeling_inference','evidence':ev}
    schema=s.Schema.model_validate({'classes':[{**element('Measure'),'parents':[],'primary_key':[['code']]},
        {**element('Year'),'parents':[],'primary_key':[['yearNumber']]}],
        'object_properties':[{**element('inYear'),'domain':'Measure','range':'Year'}],
        'data_properties':[{**element('amount'),'domain':'Measure','datatype':'decimal','numeric_role':'quantity','period_path':['inYear','yearNumber']},
                           {**element('code'),'domain':'Measure','datatype':'string'},
                           {**element('yearNumber'),'domain':'Year','datatype':'integer','numeric_role':'identifier'}]}).model_dump()
    graph={'entities':[{'id':'obs','class_id':'Measure','label':'Revenue','evidence':ev},
                       {'id':'unpredictable_uuid','class_id':'Year','label':'FY2019','evidence':ev}],
        'data_facts':[{'id':'v','subject':'obs','predicate':'amount','value':'12','evidence':ev,
                      'unit':{'kind':'currency','unit':'$','multiplier':'1000000','evidence':ev}},
                     {'id':'codeFact','subject':'obs','predicate':'code','value':'revenue','unit':None,'evidence':ev},
                     {'id':'yearFact','subject':'unpredictable_uuid','predicate':'yearNumber','value':'2019','evidence':ev,
                      'unit':{'kind':'scalar','unit':'year','multiplier':'1','evidence':[]}}],
        'object_facts':[{'id':'period','subject':'obs','predicate':'inYear','object':'unpredictable_uuid','evidence':ev}], 'issues':[]}
    return schema,graph,element


def function():
    schema,graph,element=fixture()
    f={**element('readRevenue'), 'parameters':[{'name':'year','kind':'entity','description':'year',
         'slot':{'type':'number','description':'fiscal year explicitly mentioned in the question'},
         'resolver':{'class_id':'Year','property_id':'yearNumber','match':'exact'}}],
       'steps':[{'id':'lookup','operator':'lookup_entities','arguments':{'entity_types':['Measure']}},
                {'id':'filter','operator':'filter_relation_connected','arguments':{'entities':{'$step':'lookup'},
                    'conditions':[{'relation_types':['inYear'],'anchor_ids':[{'$param':'year'}],'direction':'outgoing'}]}},
                {'id':'project','operator':'project_properties','arguments':{'entities':{'$step':'filter'},'property_names':['amount']}},
                {'id':'value','operator':'select_value','arguments':{'items':{'$step':'project'},'field':'amount'}}],
       'output_step':'value','output_kind':'numeric','schema_dependencies':['Measure','Year','inYear','yearNumber','amount'],
       'semantic_task':'lookup','answer_ready':True}
    return schema,graph,s.FunctionDef.model_validate(f).model_dump()


def test_operator_contracts_preserve_keys_handle_generators_and_reject_wrong_args():
    entities=[{'id':'a','type':'T','primary_key':{'code':'A'},'properties':{'amount':2}},
              {'id':'b','type':'T','primary_key':{'code':'B'},'properties':{'amount':4}}]
    graph={'entities':entities,'relations':[]}
    projected=c.call('project_properties',{'entities':entities,'property_names':['amount']},graph)
    assert projected[0]['primary_key']=={'code':'A'}
    assert c.call('aggregate_values',{'items':iter(projected),'request':{'operation':'count'}},graph)['value']==2
    assert c.call('filter_numeric',{'entities':projected,'conditions':[{'field':'amount','minimum':3}]},graph)['entities'][0]['id']=='b'
    with pytest.raises(ValueError):c.call('lookup_entities',{'class_id':'T'},graph)
    with pytest.raises(ValueError):c.call('aggregate_values',{'items':entities,'request':{'operation':'distinct'}},graph)


def test_compose_contract_catches_param_shape_and_step_reference_type_before_execution():
    schema,graph,f=function()
    library,_=s.patch_functions([],{'upsert':[f],'rationale':'test'},schema,{'source':'in millions'})
    bad=deepcopy(f);bad['steps'][0]['arguments']={'class_id':'Measure'}
    with pytest.raises(ValueError,match='arguments'):s.FunctionDef.model_validate(bad)
    bad=deepcopy(f);bad['steps'][0]['arguments']={'entity_ids':{'$param':'year'}}
    with pytest.raises(ValueError):s.patch_functions([],{'upsert':[bad],'rationale':'wrong scalar/list'},schema,{'source':'in millions'})
    bad=deepcopy(f)
    bad['steps']=[{'id':'lookup','operator':'lookup_entities','arguments':{'entity_types':['Measure']}},
        {'id':'column','operator':'column_values','arguments':{'items':{'$step':'lookup'},'field':'code'}},
        {'id':'formatted','operator':'format_values','arguments':{'items':{'$step':'column'},'style':'text'}}]
    bad['output_step']='formatted';bad['output_kind']='text'
    with pytest.raises(ValueError,match='OUTPUT_TYPE'):
        s.patch_functions([],{'upsert':[bad],'rationale':'list cannot become scalar implicitly'},schema,{'source':'in millions'})


def test_native_primary_key_lookup_uses_typed_metadata():
    schema,graph,_=fixture()
    from fibo_hybridqa.oak_runtime_v4 import dispatch
    result,_=dispatch('lookup_entities',{'entity_types':['Year'],'primary_key':{'yearNumber':2019}},schema,graph)
    assert result['entities'][0]['id']=='unpredictable_uuid'


def test_native_traversal_categorical_overlap_and_grouped_aggregation():
    graph={'entities':[
        {'id':'a','type':'T','primary_key':{'code':'A'},'properties':{'tags':['x','y'],'category':'yes','amount':2}},
        {'id':'b','type':'T','primary_key':{'code':'B'},'properties':{'tags':['y'],'category':'no','amount':5}}],
        'relations':[{'id':'r','type':'linked','source':'a','target':'b','properties':{}}]}
    back=c.call('traverse_relations',{'start_entity_ids':['b'],'direction':'incoming','relation_types':['linked']},graph)
    assert {e['id'] for e in back['entities']}=={'a','b'}
    selected=c.call('filter_categorical',{'entities':graph['entities'],'conditions':[{'field':'category','values':['yes']}]},graph)
    assert [e['id'] for e in selected['entities']]==['a']
    overlap=c.call('filter_set_overlap',{'entities':graph['entities'],'conditions':[{'field':'tags','values':['x','y'],'mode':'all'}]},graph)
    assert [e['id'] for e in overlap['entities']]==['a']
    grouped=c.call('aggregate_values',{'items':graph['entities'],'request':{'operation':'sum','field':'amount','group_by':'category'}},graph)
    assert len(grouped['value'])==2


def test_unverified_unit_is_quarantined_without_discarding_text_or_guessing_scale():
    from fibo_hybridqa.source_units_v4 import validate_context
    source={'context_id':'s','table':{'cells':[{'id':'v','row':0,'column':0,'raw_text':'12'}]},'paragraphs':[]}
    value={'units':[{'id':'bad','kind':'currency','unit':'$','multiplier':'1000000','evidence':[{'source_id':'v','quote':'12'}]}],
           'bindings':[{'cell_aliases':['c0'],'unit_id':'bad'}],'issues':[]}
    result=validate_context(value,source)
    assert result['units'][0]['kind']=='unknown' and result['unit_validation'][0]['proposed']['multiplier']=='1000000'


def test_real_slot_extractor_resolves_value_to_actual_entity_id(monkeypatch,tmp_path):
    schema,graph,f=function();calls=[]
    real=s.invoke
    def invoke(client,prompt,payload,model,validator,cache):
        calls.append((payload,client.env['LLM_MAX_TOKENS']))
        return {'slots':{'year':{'value':2019,'evidence':'2019','basis':'explicit'}}},'slot-key'
    monkeypatch.setattr(s,'invoke',invoke)
    client=SimpleNamespace(env={'LLM_MAX_TOKENS':'16000'})
    args,record=extract_arguments(client,'Revenue in 2019',f,schema,graph,tmp_path)
    assert args=={'year':'unpredictable_uuid'}
    assert record['slots']['year']['evidence']=='2019' and calls[0][1]=='2000'
    assert client.env['LLM_MAX_TOKENS']=='16000'
    result=s.run_function(f,args,schema,graph)
    assert float(result['value'])==12000000


def test_binding_checks_require_year_fact_not_year_shaped_id_and_detect_duplicate_keys():
    schema,graph,_=fixture();assert binding_issues(schema,graph)==[]
    graph['data_facts']=[f for f in graph['data_facts'] if f['id']!='yearFact']
    issues=binding_issues(schema,graph)
    assert any(i['code']=='PERIOD_BINDING' for i in issues)
    assert any(i['code']=='IDENTITY_BINDING' for i in issues)


def test_optional_parameters_and_partial_function_trace():
    schema,graph,f=function()
    f['parameters']=[{'name':'unused','kind':'string','description':'optional','required':False,'default':'all','nullable':False}]
    f['steps']=[{'id':'lookup','operator':'lookup_entities','arguments':{'entity_types':['Year']}},
                {'id':'out','operator':'select_value','arguments':{'items':{'$step':'lookup'},'field':'yearNumber'}}]
    f['output_step']='out'
    f=s.FunctionDef.model_validate(f).model_dump()
    assert float(s.run_function(f,{},schema,graph)['value'])==2019
    f['steps'][0]['arguments']['entity_types']=['unknown']
    with pytest.raises(ValueError) as caught:s.run_function(f,{},schema,graph)
    assert caught.value.partial_trace[-1]['step_id']=='lookup'


def test_agent_has_no_direct_graph_or_calculate_and_copies_exact_function_result(monkeypatch,tmp_path):
    schema,graph,f=function();f['parameters']=[]
    f['steps']=[{'id':'x','operator':'lookup_fact','parameter':'fact'}]  # Replace execution with a grounded finite Decimal result.
    actions=iter([{'action':'call_function','function_id':f['id']},{'action':'finish','result_id':'result1'}]);packets=[]
    def invoke(client,prompt,packet,model,validator,cache):
        packets.append(packet);return model.model_validate(next(actions)).model_dump(),'key'
    monkeypatch.setattr(s,'invoke',invoke)
    import fibo_hybridqa.frozen_function_agent as a
    value='0.03809523809523809523809523810'
    monkeypatch.setattr(a,'call_from_question',lambda *args:({'value':value,'kind':'numeric','fact_ids':['v'],'function_id':f['id'],'answer_ready':True,'trace':[]},{}))
    trace=run_agent(None,'','q',schema,graph,tmp_path,functions=[f])
    assert trace['answer']['value']==value and trace['answer_from_function']==f['id']
    assert not {'graph','source','entity_catalog','operator_catalog'} & packets[0].keys()
    for action in ['calculate','query_graph','oak_operator']:
        with pytest.raises(ValueError):FunctionAction.model_validate({'action':action})


def test_schema_gate_keeps_structural_improvement_despite_small_f1_drop():
    schema,graph,_=fixture();before=deepcopy(graph)
    before['data_facts']=[f for f in before['data_facts'] if f['id']!='yearFact']
    candidate=deepcopy(schema);candidate['classes'][0]['description']='corrected'
    gate=acceptance_gate(schema,candidate,before,graph,{'em':0,'f1':.96},{'em':0,'f1':.95},[],[],True)
    assert gate['schema_status']=='adopted' and gate['function_status']=='pending'
    diagnosis={'issues':[{'id':'bug','category':'executor','blocking':True}]}
    assert routes(diagnosis)[0]['route']=='runtime_incident' and routes(diagnosis)[0]['blocks_freeze']
