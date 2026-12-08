from copy import deepcopy
import json
from types import SimpleNamespace
import pytest
from fibo_hybridqa import sequential_schema_v2 as s
from fibo_hybridqa.oak_runtime import dispatch, graph_adapter, numeric_value, run_function, compatible_arithmetic


def fixture():
    ev=[{'source_id':'caption','quote':'in millions'}]
    def item(id):
        return {'id':id,'label':id,'description':'source','evidence':ev,'origin':'modeling_inference'}
    schema={'classes':[{**item('Measure'),'parents':[]},{**item('Detail'),'parents':['Measure']}],
        'object_properties':[{**item('related'),'domain':'Measure','range':'Measure'}],
        'data_properties':[{**item('amount'),'domain':'Measure','datatype':'decimal','numeric_role':'quantity'}], 'constraints':[]}
    graph={'entities':[{'id':'a','class_id':'Detail','label':'Revenue','evidence':ev},
                       {'id':'b','class_id':'Measure','label':'Cost','evidence':ev}],
        'data_facts':[{'id':'actualRevenue','subject':'a','predicate':'amount','value':'12','evidence':ev,
                      'unit':{'kind':'currency','unit':'$','multiplier':'1000000','evidence':ev}},
                     {'id':'actualCost','subject':'b','predicate':'amount','value':'8','evidence':ev,
                      'unit':{'kind':'currency','unit':'$','multiplier':'1000000','evidence':ev}}],
        'object_facts':[{'id':'edge','subject':'a','predicate':'related','object':'b','evidence':ev}], 'issues':[]}
    return schema,graph,ev


def test_real_oak_import_subclass_lookup_and_incoming_traversal():
    schema,graph,_=fixture()
    result,proof=dispatch('lookup_entities',{'entity_types':['Measure']},schema,graph)
    assert {e['id'] for e in result['entities']}=={'a','b'}
    assert 'actualRevenue' in proof
    result,proof=dispatch('traverse_relations',{'start_entity_ids':['b'],'relation_types':['related'],
        'direction':'incoming','max_hops':1,'include_starting_entities':False},schema,graph)
    assert [e['id'] for e in result['entities']]==['a']
    assert 'edge' in proof
    assert s.operator_manifest()['implementation'].replace('\\','/').endswith('fibo_hybridqa/_vendor/oak')


def test_units_normalized_once_and_unknown_or_unevidenced_scale_rejected():
    schema,graph,_=fixture()
    assert s.validate_quantities(graph,schema,{'caption':'in millions'}) is graph
    assert numeric_value(graph['data_facts'][0])=='12000000'
    assert graph_adapter(schema,graph)['entities'][0]['properties']['amount']==12000000
    bad=deepcopy(graph); bad['data_facts'][0]['unit']['multiplier']='1000'
    with pytest.raises(ValueError,match='evidence'):s.validate_quantities(bad,schema,{'caption':'in millions'})
    bad=deepcopy(graph); bad['data_facts'][0]['unit']['kind']='unknown'
    with pytest.raises(ValueError,match='Unknown'):numeric_value(bad['data_facts'][0])
    assert graph_adapter(schema,bad)['entities'][0]['properties']['amount'] is None
    for quote in ['$m','$836.3m','USD m']:
        compact=deepcopy(graph)
        for f in compact['data_facts']:f['unit']['evidence']=[{'source_id':'caption','quote':quote}]
        s.validate_quantities(compact,schema,{'caption':quote})


def test_functions_really_query_filter_project_without_prefound_facts():
    schema,graph,ev=fixture()
    f={'id':'getAmount','label':'amount','description':'Query and project','evidence':ev,
       'parameters':[{'name':'label','kind':'string','class_id':None,'property_id':None,'description':'requested label'}],
       'steps':[{'id':'found','operator':'lookup_entities','arguments':{'entity_types':['Measure'],
                   'name_query':{'$param':'label'},'fuzzy':False},'parameter':None,'expression':None},
                {'id':'projection','operator':'project_properties','arguments':{'entities':{'$step':'found'},
                   'property_names':['amount']},'parameter':None,'expression':None},
                {'id':'scalar','operator':'select_value','arguments':{'items':{'$step':'projection'},'field':'amount'},
                   'parameter':None,'expression':None}],
       'output_step':'scalar','output_kind':'numeric','schema_dependencies':['Measure','amount'],'answer_ready':True}
    library,_=s.patch_functions([],{'upsert':[f],'rationale':'grounded'},schema,{'caption':'in millions'})
    result=run_function(library[0],{'label':'Revenue'},schema,graph,observed=set())
    assert float(result['value'])==12000000
    assert set(result['fact_ids'])=={'actualRevenue','entity:a'}
    f['steps'][0]['arguments'].pop('name_query')
    with pytest.raises(ValueError,match='exactly one'):run_function(f,{'label':'Revenue'},schema,graph)


def test_multiple_values_not_overwritten_and_currencies_not_mixed():
    schema,graph,_=fixture()
    graph['data_facts'].append({**deepcopy(graph['data_facts'][0]),'id':'otherAmount','value':'15'})
    assert graph_adapter(schema,graph)['entities'][0]['properties']['amount']==[12000000,15000000]
    graph['data_facts'][1]['unit']['unit']='EUR'
    with pytest.raises(ValueError,match='currencies'):
        compatible_arithmetic('x-y',['actualRevenue','actualCost'],graph)


def test_explicit_calculation_bindings_and_base_unit_finish(tmp_path,monkeypatch):
    schema,graph,_=fixture()
    actions=iter([{'action':'query_graph'}, {'action':'calculate','fact_ids':['actualRevenue','actualCost'],
        'bindings':{'f1':'actualRevenue','f2':'actualCost'},'expression':'f1-f2'},
        {'action':'finish','answer':{'kind':'numeric','value':'4000000'},'result_id':'result2'}])
    def invoke(*args):return s.Action.model_validate(next(actions)).model_dump(),'test'
    monkeypatch.setattr(s,'invoke',invoke)
    result=s.run_agent(None,'','q',schema,graph,tmp_path)
    assert result['answer']['value']=='4000000'
    assert set(result['support'])=={'actualRevenue','actualCost'}


def test_repeated_empty_action_stops_before_budget(tmp_path,monkeypatch):
    schema,graph,_=fixture()
    def invoke(*args):return s.Action(action='query_graph',text='missing').model_dump(),'test'
    monkeypatch.setattr(s,'invoke',invoke)
    result=s.run_agent(None,'','q',schema,graph,tmp_path,max_turns=20)
    assert len(result['events'])==3
    assert result['reason']=='repeated_action_no_progress'


def test_semantic_feedback_and_repair_regression_gate(tmp_path,monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    runner=importlib.import_module('run_sequential_schema_v2')
    schema,graph,_=fixture()
    folder=tmp_path/'questions/001'
    s.save(folder/'result.json',{})
    s.save(folder/'initial/graph.json',graph)
    s.save(folder/'initial/function_tests.json',{'tests':[{'function_id':'oldCorrect','semantic_status':'passed',
        'arguments':{},'result':{'kind':'numeric','value':'4'}}]})
    failures=runner.regression_gate(tmp_path,2,schema,[])
    assert failures[0]['function_id']=='oldCorrect'


def test_global_kernel_diagnosis_can_cite_verified_earlier_training_source(monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    runner=importlib.import_module('run_sequential_schema_v2')
    diagnosis={'repair_needed':True,'schema_issues':[], 'function_issues':[
        {'evidence':[{'source_id':'earlier','quote':'Capital expenditures'}]}]}
    assert runner.validate_diagnosis(diagnosis,{'earlier':'Capital expenditures','current':'Operating Income'}) is diagnosis
    with pytest.raises(ValueError):runner.validate_diagnosis(diagnosis,{'current':'Operating Income'})


def test_wrong_alias_is_not_silently_bound_and_missing_unit_quarantined(tmp_path,monkeypatch):
    schema,graph,_=fixture()
    actions=iter([{'action':'query_graph'},{'action':'calculate','fact_ids':['actualRevenue','actualCost'],'expression':'f1-f2'},
                  {'action':'abstain','reason':'bad alias'}])
    monkeypatch.setattr(s,'invoke',lambda *args:(s.Action.model_validate(next(actions)).model_dump(),'test'))
    result=s.run_agent(None,'','q',schema,graph,tmp_path)
    assert 'available variables: actualCost,actualRevenue' in result['events'][1]['observation']['error']
    graph['data_facts'][0]['unit']=None
    clean=s.quarantine_graph(graph,schema,{'caption':'in millions'})
    assert [f['id'] for f in clean['data_facts']]==['actualCost']


def test_freeze_excludes_semantically_failed_exact_function_version(tmp_path,monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    runner=importlib.import_module('run_frozen_sequential_15_v2')
    monkeypatch.setattr(runner,'ROOT',tmp_path)
    training=tmp_path/'training'
    definitions=[{'id':'badAnswer','steps':[]},{'id':'helper','steps':[]}]
    folder=training/'questions/001/initial'
    s.save(folder/'functions.json',definitions)
    s.save(folder/'function_tests.json',{'tests':[
        {'function_id':'badAnswer','status':'passed','semantic_status':'failed'},
        {'function_id':'badAnswer','status':'passed','semantic_status':'not_task_answer_test'},
        {'function_id':'helper','status':'passed','semantic_status':'not_task_answer_test'}]})
    eligible,decisions=runner.eligible_functions(training,definitions)
    assert [f['id'] for f in eligible]==['helper']
    assert decisions[0]['has_failed_task_answer_test'] is True


def test_frozen_validation_failure_is_recorded_without_changing_kernel(tmp_path,monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    runner=importlib.import_module('run_frozen_sequential_15_v2')
    schema,_,_=fixture();before=s.digest(schema)
    def invalid(*args):raise ValueError('Scale lacks source evidence')
    monkeypatch.setattr(runner,'build_graph',invalid)
    graph,key,trace,error=runner.infer_one(None,{},'q',schema,[],tmp_path,tmp_path/'cache',20)
    assert error['stage']=='build' and trace['answer'] is None
    assert trace['agent_not_started'] is True and s.digest(schema)==before
    assert (tmp_path/'execution_error.json').exists()
    assert graph['data_facts']==[]


def test_source_caption_unit_binding_rejects_dollar_equals_one():
    from fibo_hybridqa.source_units import validate_context, expand_graph
    schema,graph,ev=fixture()
    source={'context_id':'ctx','table':{'cells':[
        {'id':'valueCell','row':1,'column':1,'raw_text':'12'},
        {'id':'yearCell','row':0,'column':1,'raw_text':'2019'}]},
        'paragraphs':[{'id':'caption','text':'in millions'}]}
    context={'units':[{'id':'millions','kind':'currency','unit':'$','multiplier':'1000000','evidence':ev},
                      {'id':'scalar','kind':'scalar','unit':'year','multiplier':'1','evidence':[]}],
             'bindings':[{'cell_aliases':['c0'],'unit_id':'millions'},{'cell_aliases':['c1'],'unit_id':'scalar'}],'issues':[]}
    validate_context(context,source)
    g=deepcopy(graph);g['data_facts']=g['data_facts'][:1];g['object_facts']=[]
    g['data_facts'][0].update(unit=None,unit_ref='scalar',evidence=[{'source_id':'valueCell','quote':'12'}])
    with pytest.raises(ValueError,match='conflicts'):expand_graph(g,source,schema,context)
    g['data_facts'][0]['unit_ref']='millions'
    built=expand_graph(g,source,schema,context)
    assert numeric_value(built['data_facts'][0])=='12000000'
    scaled=deepcopy(g);scaled['data_facts'][0]['value']='12000000'
    with pytest.raises(ValueError,match='REPORTED value'):expand_graph(scaled,source,schema,context)
    bad=deepcopy(context);bad['bindings'][0]['cell_aliases']=[]
    with pytest.raises(ValueError,match='exactly once'):validate_context(bad,source)


def test_numeric_year_cannot_be_scaled_currency_and_numeric_selector_is_allowed():
    schema,graph,ev=fixture()
    wrong=deepcopy(schema);wrong['data_properties'][0]['numeric_role']='identifier'
    with pytest.raises(ValueError,match='identifier/year'):
        s.validate_quantities(graph,wrong,{'caption':'in millions'})
    f={'id':'filterAmount','parameters':[{'name':'threshold','kind':'number','class_id':None,'property_id':None}],
       'steps':[{'id':'all','operator':'lookup_entities','arguments':{'entity_types':['Measure']}},
                {'id':'filtered','operator':'filter_numeric','arguments':{'entities':{'$step':'all'},
                    'conditions':[{'field':'amount','minimum':{'$param':'threshold'}}]}},
                {'id':'counted','operator':'aggregate_values','arguments':{'items':{'$step':'filtered'},'request':{'operation':'count'}}},
                {'id':'result','operator':'select_value','arguments':{'items':{'$step':'counted'}}}],
       'output_step':'result','output_kind':'numeric'}
    assert run_function(f,{'threshold':9000000},schema,graph)['value']=='1'
    f['steps']=[{'id':'result','operator':'calculate','expression':'threshold+threshold'}]
    with pytest.raises(ValueError,match='evidenced BASE-unit'):
        run_function(f,{'threshold':777},schema,graph)


def test_percent_rate_is_a_dimensionless_scalar_with_percent_scale():
    schema,graph,_=fixture()
    schema['data_properties'][0]['numeric_role']='scalar'
    graph['data_facts']=graph['data_facts'][:1]
    fact=graph['data_facts'][0]
    fact.update(value='3.35',unit={'kind':'percent','unit':'%','multiplier':'0.01',
                                 'evidence':[{'source_id':'rate','quote':'3.35%'}]})
    s.validate_quantities(graph,schema,{'rate':'3.35%'})
    assert numeric_value(fact)=='0.0335'
    for quote in ['3.35 per cent','3.35 percent','3.35 per-cent']:
        fact['unit']['evidence']=[{'source_id':'rate','quote':quote}]
        s.validate_quantities(graph,schema,{'rate':quote})


def test_schema_name_property_never_collides_with_entity_label():
    schema,graph,ev=fixture()
    schema['data_properties'].append({'id':'name','domain':'Measure','datatype':'string'})
    graph['data_facts'].append({'id':'theName','subject':'a','predicate':'name','value':'actual name','unit':None,'evidence':ev})
    assert graph_adapter(schema,graph)['entities'][0]['properties']['name']=='actual name'


def test_model_named_comparison_paths_reject_cross_basis_without_fixed_predicates():
    schema,graph,ev=fixture()
    schema['data_properties'][0].update(period_path=['ModelTime'],comparison_keys=[['ModelBasis']])
    for pid,datatype,role in [('ModelTime','integer','identifier'),('ModelBasis','string','unspecified')]:
        schema['data_properties'].append({'id':pid,'label':pid,'description':'source','domain':'Measure',
            'datatype':datatype,'numeric_role':role,'evidence':ev,'origin':'modeling_inference'})
    for subject,year,basis in [('a','2019','recast'),('b','2018','original')]:
        graph['data_facts'] += [
            {'id':subject+'Time','subject':subject,'predicate':'ModelTime','value':year,'evidence':ev,
             'unit':{'kind':'scalar','unit':'year','multiplier':'1','evidence':[]}},
            {'id':subject+'Basis','subject':subject,'predicate':'ModelBasis','value':basis,'evidence':ev,'unit':None}]
    s.check_schema(schema,{'caption':'in millions'})
    with pytest.raises(ValueError,match='comparison key'):
        compatible_arithmetic('x-y',['actualRevenue','actualCost'],graph,schema)
    graph['data_facts'][-1]['value']='recast'
    compatible_arithmetic('x-y',['actualRevenue','actualCost'],graph,schema)
    bad=deepcopy(schema);bad['data_properties'][0]['period_path']=['notLearned']
    with pytest.raises(ValueError,match='binding path'):s.check_schema(bad,{'caption':'in millions'})
    contradictory=deepcopy(schema)
    contradictory['data_properties'][0]['comparison_keys']=[['ModelTime']]
    with pytest.raises(ValueError,match='same period/year'):
        s.check_schema(contradictory,{'caption':'in millions'})
