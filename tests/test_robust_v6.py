from copy import deepcopy
from pathlib import Path
import json,sys
import pytest
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa.source_units_hybridqa_v6 import validate_context,expand_graph
from fibo_hybridqa.graph_identity_v6 import normalize_graph_ids
from fibo_hybridqa.graph_quality_v6 import assess_graph_quality,freeze_readiness
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.coverage_policy_v6 import coverage_report,require_valid_references
from fibo_hybridqa.requirements_v6 import validate_draft
from fibo_hybridqa.oak_runtime_v6 import numeric_value,compatible_arithmetic

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from experiment_data_hybridqa_v1 import load_inputs,read,ROOT
from fibo_hybridqa.hybridqa_data import sampled_source

BASE=ROOT/'outputs/hybridqa_football_oak_catalog_v5/pilot5/train'


def failure(name):
    record=read(BASE/'cache'/name)
    return json.loads(record['attempts'][-1]['raw_response'].strip().removeprefix('```json').removesuffix('```'))


def test_actual_spain_area_failure_is_repaired_from_original_evidence():
    sources,qs,_,_=load_inputs();source=sources[qs[0]['context_id']]
    schema=read(BASE/'questions/001/schema_draft.json')
    unit_records=[read(p).get('response',{}) for p in (BASE/'cache').glob('*.json') if not p.name.startswith('failed-')]
    raw=next(r for r in unit_records if {u['id'] for u in r.get('units',[])}=={'rank','apps'})
    context=validate_context(raw,source)
    assert any(u['kind']=='physical' and u['unit']=='km2' for u in context['units'])
    value=failure('failed-06154ef59afbdc6e619e65a149af693d3c3798271a5aa49159104889b4372bb0.json')
    graph=expand_graph(value,source,schema,context)
    areas=[f for f in graph['data_facts'] if f['predicate']=='nationArea' and f['value']=='505990']
    assert areas and areas[0]['unit']['kind']=='physical' and areas[0]['unit']['unit']=='km2'
    assert numeric_value(areas[0])=='505990' and len(graph['entities'])>0


def test_actual_duplicate_fact_ids_become_distinct_and_references_stay_valid():
    value=failure('failed-94515c01da877397f0e1f5f3b5c1fe8c0ab5657edecfa42b04482b37b7030469.json')
    schema=read(BASE/'questions/005/schema_candidate.json')
    graph,audit=normalize_graph_ids(value,schema,'fixture-context')
    ids=[x['id'] for k in ('entities','object_facts','data_facts') for x in graph[k]]
    assert len(ids)==len(set(ids))
    renamed=[x for x in audit['id_map'] if x['model_id']=='dfChemelilName']
    assert len(renamed)==2 and len({x['generated_id'] for x in renamed})==2
    entities={e['id'] for e in graph['entities']}
    assert all(f['subject'] in entities for k in ('object_facts','data_facts') for f in graph[k])
    reordered=deepcopy(value)
    for k in ('entities','object_facts','data_facts'):reordered[k].reverse()
    again,_=normalize_graph_ids(reordered,schema,'fixture-context')
    assert {e['id'] for e in graph['entities']}=={e['id'] for e in again['entities']}


def test_actual_identity_mapping_failure_is_reported_for_review_not_rejected():
    sources,qs,_,_=load_inputs();material={}
    for q in qs[:3]:material.update(s.source_material(sources[q['context_id']]))
    requirements=read(BASE/'questions/003/requirements.json')['requirements']
    previous=read(BASE/'questions/002/schema_adopted.json')
    raw=failure('failed-158acde6605779dea7e79ed5569644855f6a85340848e2c7c542b9156ac76624.json')
    value=validate_draft(raw,previous,requirements,material,sampled_source(sources[qs[2]['context_id']]))
    schema=policy.patch_schema(previous,value['schema_patch'],material)
    report=coverage_report(requirements,schema,value['coverage'])
    item=next(c for c in report['checks'] if c['requirement_id']=='N7')
    assert item['status']=='review_required' and not report['semantics_verified']
    value['coverage'][-1]['schema_ids']=['GhostProperty']
    with pytest.raises(ValueError,match='GhostProperty'):
        require_valid_references(coverage_report(requirements,schema,value['coverage']))


def test_self_equivalence_only_is_removed():
    schema=read(BASE/'questions/004/schema_adopted.json');prop=deepcopy(schema['object_properties'][0])
    prop['equivalent_properties']=[prop['id']]
    patch={'object_properties_upsert':[prop],'rationale':'Reuse existing property'}
    sources,qs,_,_=load_inputs();material={}
    for q in qs[:4]:material.update(s.source_material(sources[q['context_id']]))
    result=policy.patch_schema(schema,patch,material)
    assert next(p for p in result['object_properties'] if p['id']==prop['id'])['equivalent_properties']==[]
    assert policy.normalization_notes(patch)[0]['code']=='removed_self_equivalence'


def test_empty_numeric_bindings_and_invalid_units_are_local_not_fatal():
    source={'context_id':'x','table':{'cells':[{'id':'c','row':0,'column':0,'raw_text':'Name'}]},
        'paragraphs':[{'id':'p','text':'Spain has an area of 505,990 km2.'}]}
    context=validate_context({'units':[],'bindings':[{'cell_aliases':['not_a_numeric_cell'],'unit_id':'missing'}],'issues':[]},source)
    assert context['bindings']==[] and context['catalog_repairs']
    assert any(u['unit']=='km2' for u in context['units'])


def test_different_physical_units_are_not_silently_combined():
    graph={'data_facts':[{'id':'a','unit':{'kind':'physical','unit':'km2'}},
                         {'id':'b','unit':{'kind':'physical','unit':'mi2'}}]}
    with pytest.raises(ValueError,match='Physical units differ'):compatible_arithmetic('aggregate+',{'a','b'},graph)


def test_ambiguous_entity_references_are_quarantined_not_guessed():
    schema={'classes':[{'id':'Person','parents':[],'primary_key':[]}],
            'object_properties':[],'data_properties':[{'id':'name','domain':'Person'}]}
    value={'entities':[{'id':'same','class_id':'Person','label':'A','evidence':[]},
                       {'id':'same','class_id':'Person','label':'B','evidence':[]}],
           'object_facts':[],'data_facts':[{'id':'f','subject':'same','predicate':'name','value':'A','evidence':[]}],'issues':[]}
    graph,audit=normalize_graph_ids(value,schema,'context')
    assert len(graph['entities'])==2 and not graph['data_facts'] and audit['quarantined_references']


def test_existing_entity_with_wrong_property_domain_is_omitted_as_schema_boundary_warning():
    schema={'classes':[{'id':'Person','parents':[],'primary_key':[]},
                       {'id':'Organization','parents':[],'primary_key':[]}],
            'object_properties':[],'data_properties':[{'id':'name','domain':'Person'}]}
    evidence={'source_id':'p','quote':'Organization name'}
    value={'entities':[
        {'id':'person','class_id':'Person','label':'Person','evidence':[evidence]},
        {'id':'org','class_id':'Organization','label':'Organization','evidence':[evidence]}],
        'object_facts':[],
        'data_facts':[{'id':'f','subject':'org','predicate':'name','value':'Organization','evidence':[evidence]}],
        'issues':[]}
    graph,audit=normalize_graph_ids(value,schema,'context')
    assert not graph['data_facts']
    assert not audit['quarantined_references']
    assert audit['binding_report']['critical_count']==0
    assert audit['binding_report']['schema_boundary_omission_count']==1
    assert audit['schema_boundary_omissions'][0]['code']=='domain_range_mismatch'


def test_unavailable_requirement_coverage_does_not_infer_all_schema_associations():
    schema={'classes':[{'id':'Title','parents':[],'primary_key':[['titleClub'],['titleSeason']]},
                       {'id':'Club','parents':[],'primary_key':[]},
                       {'id':'Season','parents':[],'primary_key':[]}],
        'object_properties':[{'id':'titleClub','domain':'Title','range':'Club'},
                             {'id':'titleSeason','domain':'Title','range':'Season'}],
        'data_properties':[]}
    coverage={'error':'requirements not mapped','all_required_covered':False,'checks':[]}
    graph={'entities':[],'object_facts':[],'data_facts':[],
        'binding_report':{'critical_count':0,'issues':[]}}
    quality=assess_graph_quality(schema,graph,coverage)
    assert quality['probe_count']==0 and quality['critical_count']==0
    assert quality['issues'][0]['code']=='requirements_coverage_unverified'


def test_shorthand_reification_uses_normalized_labels_and_typed_participants():
    schema={'classes':[
                {'id':'Club','parents':[],'primary_key':[['clubName']]},
                {'id':'Season','parents':[],'primary_key':[['seasonLabel']]},
                {'id':'Title','parents':[],'primary_key':[['titleClub'],['titleSeason']]}],
            'object_properties':[
                {'id':'titleClub','domain':'Title','range':'Club'},
                {'id':'titleSeason','domain':'Title','range':'Season'}],
            'data_properties':[{'id':'clubName','domain':'Club'},
                               {'id':'seasonLabel','domain':'Season'}]}
    evidence={'source_id':'cell','quote':'Al-Talaba 1992-93'}
    value={'entities':[
        {'id':'club','class_id':'Club','label':'Al-Talaba','evidence':[evidence]},
        {'id':'season','class_id':'Season','label':'1992-93','evidence':[evidence]}],
        'object_facts':[{'id':'won','subject':'AlTalaba','predicate':'titleClub',
                         'object':'1992-93','evidence':[evidence]}],
        'data_facts':[],'issues':[]}
    graph,audit=normalize_graph_ids(value,schema,'context')
    titles=[e for e in graph['entities'] if e['class_id']=='Title']
    assert len(titles)==1
    assert {f['predicate'] for f in graph['object_facts']}=={'titleClub','titleSeason'}
    assert audit['binding_report']['repaired_reification_count']==1
    coverage=[{'status':'covered','schema_ids':['Title','titleClub','titleSeason']}]
    quality=assess_graph_quality(schema,graph,coverage)
    assert quality['passed'] and quality['probes'][0]['complete_instance_count']==1


def test_core_composite_entity_with_data_primary_key_is_not_reification_probe():
    schema={'classes':[{'id':'Club','parents':[],'primary_key':[['clubName']]}],
        'object_properties':[{'id':'homeGround','domain':'Club','range':'Stadium'},
                             {'id':'clubCity','domain':'Club','range':'City'}],
        'data_properties':[{'id':'clubName','domain':'Club'}]}
    graph={'entities':[],'object_facts':[],'data_facts':[],'binding_report':{'critical_count':0}}
    coverage=[{'status':'covered','schema_ids':['Club','homeGround','clubCity']}]
    assert assess_graph_quality(schema,graph,coverage)['probe_count']==0


def test_participant_missing_is_warning_only_when_a_complete_path_exists():
    schema={'classes':[
        {'id':'Title','parents':[],'primary_key':[['titleClub'],['titleSeason']]},
        {'id':'Club','parents':[],'primary_key':[]},
        {'id':'Season','parents':[],'primary_key':[]}],
        'object_properties':[
            {'id':'titleClub','domain':'Title','range':'Club'},
            {'id':'titleSeason','domain':'Title','range':'Season'}],
        'data_properties':[]}
    entities=[{'id':'t1','class_id':'Title'},{'id':'t2','class_id':'Title'},
              {'id':'c1','class_id':'Club'},{'id':'s1','class_id':'Season'}]
    facts=[{'id':'a','subject':'t1','predicate':'titleClub','object':'c1'},
           {'id':'b','subject':'t1','predicate':'titleSeason','object':'s1'},
           {'id':'c','subject':'t2','predicate':'titleClub','object':'c1'}]
    graph={'entities':entities,'object_facts':facts,'data_facts':[],
        'binding_report':{'critical_count':1,'issues':[{'code':'unresolved_or_type_mismatch',
            'severity':'critical','predicate':'titleSeason','item_id':'missing'}]}}
    coverage=[{'status':'covered','schema_ids':['Title','titleClub','titleSeason']}]
    quality=assess_graph_quality(schema,graph,coverage)
    assert quality['passed'] and quality['critical_count']==0
    assert quality['downgraded_binding_issue_count']==1


def test_freeze_requires_graph_quality_and_ontology_review():
    row={'graph_quality_passed':True,'ontology_review_passed':True}
    assert freeze_readiness([{'id':'f'}],[row],[])['ready']
    assert freeze_readiness([{'id':'f'}],[{**row,'graph_quality_passed':False}],[])[
        'blockers']==['graph_quality_failed']
    assert freeze_readiness([{'id':'f'}],[{**row,'ontology_review_passed':False}],[])[
        'blockers']==['ontology_review_failed']
    assert freeze_readiness([{'id':'f'}],[row],[{'code':'runtime'}])['blockers']==[
        'runtime_incidents']


def test_punctuation_spacing_evidence_is_repaired_to_exact_source():
    material={'p':'It was won by Brazil, who beat Australia 6-0 in the final.'}
    items=[{'id':'e','evidence':[{'source_id':'p',
        'quote':'It was won by Brazil , who beat Australia 6-0 in the final.'}]}]
    audit=s.repair_evidence_spacing(items,material)
    assert items[0]['evidence'][0]['quote']=='It was won by Brazil, who beat Australia 6-0 in the final.'
    assert audit[0]['change']=='punctuation_adjacent_whitespace_only'


def test_date_datatype_is_canonicalized_from_exact_source_text():
    schema={'classes':[{'id':'Event','parents':[],'primary_key':[]}],
        'object_properties':[],
        'data_properties':[{'id':'qualificationDate','domain':'Event','datatype':'date'}]}
    source={'context_id':'date-source','table':{'cells':[]},
        'paragraphs':[{'id':'p','text':'17 July 1994'}]}
    context=validate_context({'units':[],'bindings':[],'issues':[]},source)
    evidence={'source_id':'p','quote':'17 July 1994'}
    value={'entities':[{'id':'e','class_id':'Event','label':'Event','evidence':[evidence]}],
        'object_facts':[],
        'data_facts':[{'id':'d','subject':'e','predicate':'qualificationDate',
            'value':'17 July 1994','evidence':[evidence]}],'issues':[]}
    graph=expand_graph(value,source,schema,context)
    fact=next(f for f in graph['data_facts'] if f['predicate']=='qualificationDate')
    assert fact['value']=='1994-07-17'
    assert graph['date_resolution_issues'][0]['effective_value']=='1994-07-17'


def test_missing_unit_preserves_unverified_number_and_other_facts():
    from test_requirements_v2 import fixture
    schema,_,make=fixture();raw=make('P1',109,'Bibo')
    raw['data_facts'][0]['unit']=None;raw['data_facts'][0]['unit_ref']='not_a_real_unit'
    source={'context_id':'unverified','table':{'cells':[]},'paragraphs':[{'id':'cell','text':'Player'}]}
    context=validate_context({'units':[],'bindings':[],'issues':[]},source)
    graph=expand_graph(raw,source,schema,context)
    # scalar Schema parameters remain scalar; quantity uncertainty never becomes zero.
    assert len(graph['data_facts'])==2 and graph['data_facts'][0]['value']=='109'
    schema['data_properties'][0]['numeric_role']='quantity'
    graph=expand_graph(raw,source,schema,context)
    fact=next(f for f in graph['data_facts'] if f['predicate']=='goals')
    assert fact['unit']['kind']=='unknown' and len(graph['data_facts'])==2
    with pytest.raises(ValueError,match='Unknown source unit'):numeric_value(fact)


def test_physical_area_executes_through_v6_operators():
    from fibo_hybridqa.oak_runtime_v6 import run_function
    from test_requirements_v2 import fixture
    schema,fn,make=fixture();graph=make('P1',109,'Bibo')
    graph['data_facts'][0].update(value='505990',unit={'kind':'physical','unit':'km2','multiplier':'1',
        'evidence':[{'source_id':'cell','quote':'505,990 km2'}]})
    schema['data_properties'][0]['numeric_role']='quantity'
    fn=deepcopy(fn);fn['parameters'][0]['name']='goals'
    assert run_function(fn,{'goals':505990},schema,graph)['value']=='Bibo'


def test_probe_collection_skips_passed_test_of_pending_function():
    from fibo_hybridqa.function_catalog_policy_v6 import accepted_execution_tests
    tests=[{'function_id':'pending','status':'passed','definition_sha256':'candidate'},
           {'function_id':'pending','status':'failed'}]
    assert list(accepted_execution_tests([],tests))==[]


def test_probe_collection_uses_exact_retained_version():
    from fibo_hybridqa.function_catalog_policy_v6 import accepted_execution_tests
    from test_requirements_v2 import fixture
    _,fn,_=fixture();old=deepcopy(fn);old['description']='Previously validated version'
    test={'function_id':fn['id'],'status':'passed','definition_sha256':s.digest(fn)}
    assert list(accepted_execution_tests([old],[test]))==[]
    assert len(list(accepted_execution_tests([fn],[test])))==1
