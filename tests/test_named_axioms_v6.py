"""Behavioral checks for Schema -> OWL -> source-grounded tool execution."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from rdflib import RDF, RDFS, OWL
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.owl_export_v4_policy import export_schema, export_graph
from fibo_hybridqa.oak_runtime_v6 import dispatch, run_function
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.reasoner_policy_v3 import reason


def fixture():
    material={'text':'Club A uses Ground A as its home ground. Club and Association mean the same kind of organization. Ground and Venue mean the same kind of place.'}
    ev=[{'source_id':'text','quote':'Club A uses Ground A as its home ground.'}]
    def element(id,**fields):
        return dict(id=id,label=id,description='Source-grounded '+id,evidence=ev,origin='modeling_inference',**fields)
    def cls(id,**fields):return element(id,**fields)
    def obj(id,domain,range,**fields):return element(id,domain=domain,range=range,semantic_role=id,**fields)
    def data(id,domain,**fields):return element(id,domain=domain,datatype='string',semantic_role=id,**fields)
    schema=policy.check_schema({
        'classes':[cls('Team'),cls('Club',parents=['Team']),cls('Association',equivalent_classes=['Club']),
                   cls('Ground'),cls('Venue',equivalent_classes=['Ground'])],
        'object_properties':[obj('home','Club','Ground',inverse_properties=['homeOf'],superproperties=['uses']),
                             obj('homeOf','Ground','Club'),obj('uses','Team','Venue',inverse_properties=['usedBy']),
                             obj('usedBy','Venue','Team')],
        'data_properties':[data('officialName','Club',superproperties=['name']),data('name','Team')],
        'constraints':[]},material)
    graph={'entities':[dict(id='c',class_id='Association',label='Club A',evidence=ev),
                       dict(id='g',class_id='Ground',label='Ground A',evidence=ev)],
           'object_facts':[dict(id='f1',subject='g',predicate='homeOf',object='c',evidence=ev)],
           'data_facts':[dict(id='f2',subject='c',predicate='officialName',value='Club A',unit=None,evidence=ev)],'issues':[]}
    return schema,graph,material


def test_patch_contract_and_dangling_references():
    schema,_,material=fixture()
    empty=policy.Schema().model_dump()
    patch={kind+'_upsert':schema[kind] for kind in schema}
    patch.update(remove_ids=[],rationale='Source-grounded named axioms')
    assert policy.patch_schema(empty,patch,material)==schema
    # Incremental upsert/repair retains older references and supports new axioms.
    assert policy.patch_schema(schema,{'rationale':'No change'},material)==schema
    with pytest.raises(ValueError,match='known class'):
        policy.patch_schema(schema,{'remove_ids':['Club'],'rationale':'Invalid dangling removal'},material)
    spec=policy.Patch.model_json_schema()['$defs']
    assert 'equivalent_classes' in spec['ClassDef']['properties']
    assert 'inverse_properties' in spec['ObjectDef']['properties']
    assert 'superproperties' in spec['DataDef']['properties']


def test_literal_object_ranges_report_all_attributes_and_explicit_repair():
    schema, _, material = fixture()
    for pid, dtype in [('displayName', 'string'), ('annualAmount', 'decimal')]:
        schema['object_properties'].append({**deepcopy(schema['object_properties'][0]),
            'id': pid, 'range': dtype, 'inverse_properties': [], 'superproperties': []})
    before = deepcopy(schema)
    with pytest.raises(s.LiteralPropertyKindError) as caught:
        policy.check_schema(schema, material)
    feedback = caught.value.feedback
    assert feedback['property_ids'] == ['displayName', 'annualAmount']
    assert feedback['expected_datatypes'] == {'displayName': 'string', 'annualAmount': 'decimal'}
    assert 'data_properties_upsert' in feedback['instruction'] and 'Do NOT declare classes' in feedback['instruction']
    assert schema == before


def test_schema_type_feedback_reaches_model_and_corrected_literal_property_passes(tmp_path):
    schema, _, material = fixture()
    bad = deepcopy(schema)
    bad['object_properties'].append({**deepcopy(bad['object_properties'][0]), 'id': 'displayName',
        'range': 'string', 'inverse_properties': [], 'superproperties': []})
    fixed = deepcopy(schema)
    fixed['data_properties'].append({**deepcopy(fixed['data_properties'][0]), 'id': 'displayName',
        'semantic_role': 'identity_name'})

    class Client:
        env, protocol, calls = {}, 'fake', 0

        def complete(self, prompt, payload):
            self.calls += 1
            if self.calls > 1:
                assert payload['validation_feedback']['code'] == 'literal_range_in_object_properties'
                assert payload['validation_feedback']['property_ids'] == ['displayName']
                assert payload['previous_invalid_response']
            return json.dumps(bad if self.calls == 1 else fixed), {}, 'stop'

    client = Client()
    result, _ = s.invoke(client, '', {}, policy.Schema,
                         lambda v: policy.check_schema(v, material), tmp_path)
    assert client.calls == 2 and any(p['id'] == 'displayName' for p in result['data_properties'])


def test_declared_class_named_like_a_datatype_is_not_reinterpreted():
    schema, _, material = fixture()
    schema['classes'].append({**deepcopy(schema['classes'][0]), 'id': 'string'})
    schema['object_properties'].append({**deepcopy(schema['object_properties'][0]), 'id': 'pointsToString',
        'range': 'string', 'inverse_properties': [], 'superproperties': []})
    assert any(p['range'] == 'string' for p in policy.check_schema(schema, material)['object_properties'])


@pytest.mark.parametrize('change,match',[
    (lambda x:x['object_properties'][0].update(inverse_properties=['name']),'object property'),
    (lambda x:x['object_properties'][0].update(inverse_properties=['uses']),'reversed'),
    (lambda x:x['object_properties'][0].update(superproperties=['homeOf']),'compatible'),
    (lambda x:x['data_properties'][0].update(superproperties=['home']),'same kind'),
    (lambda x:x['classes'][2].update(equivalent_classes=['Missing']),'known class'),
    (lambda x:x['data_properties'][0].update(numeric_role='quantity'),'numeric/unit'),
])
def test_bad_axioms_are_rejected(change,match):
    schema,_,material=fixture();change(schema)
    with pytest.raises(ValueError,match=match):policy.check_schema(schema,material)


def test_combined_closure_is_directional_idempotent_and_source_grounded():
    schema,graph,material=fixture();before=deepcopy(graph)
    result=enrich(schema,graph)
    assert graph==before
    assert {(f['subject'],f['predicate'],f['object']) for f in result['object_facts']}=={
        ('g','homeOf','c'),('c','home','g'),('c','uses','g'),('g','usedBy','c')}
    assert {(f['predicate'],f['value']) for f in result['data_facts']}=={('officialName','Club A'),('name','Club A')}
    assert enrich(schema,result)==result
    assert len(result['entities'])==2
    assert any(a['entity_id']=='c' and a['class_id']=='Team' for a in result['class_assertions'])
    assert any(a['entity_id']=='g' and a['class_id']=='Venue' for a in result['class_assertions'])
    assert {a['rule'] for a in result['axiom_derivations']}=={'owl:inverseOf','rdfs:subPropertyOf'}
    check_graph({k:result[k] for k in ('entities','object_facts','data_facts','issues')},schema,material)
    # A broad fact must not imply the narrower relation or a more specific name.
    broad=deepcopy(graph);broad['object_facts'][0].update(subject='c',predicate='uses',object='g')
    broad['data_facts'][0]['predicate']='name'
    result=enrich(schema,broad)
    assert all(f['predicate'] not in ('home','homeOf') for f in result['object_facts'])
    assert all(f['predicate']!='officialName' for f in result['data_facts'])


def test_equivalent_property_combines_with_inverse_and_subproperty():
    schema,graph,material=fixture()
    alias=deepcopy(schema['object_properties'][0]);alias.update(id='homeAlias',equivalent_properties=['home'],
        inverse_properties=[],superproperties=[])
    schema['object_properties'].append(alias);schema=policy.check_schema(schema,material)
    graph['object_facts'][0].update(subject='c',predicate='homeAlias',object='g')
    result=enrich(schema,graph)
    assert {f['predicate'] for f in result['object_facts']}=={'homeAlias','home','homeOf','uses','usedBy'}
    assert enrich(schema,result)==result


def test_numeric_subproperty_preserves_units_without_collapsing_distinct_scales():
    schema,graph,material=fixture()
    template=deepcopy(schema['data_properties'][0])
    template.update(id='reportedCount',datatype='decimal',numeric_role='quantity',superproperties=['count'],semantic_role='reported_count')
    parent={**deepcopy(template),'id':'count','superproperties':[],'semantic_role':'count'}
    schema['data_properties'].extend([template,parent]);schema=policy.check_schema(schema,material)
    fact=deepcopy(graph['data_facts'][0]);fact.update(id='count1',predicate='reportedCount',value='2',
        unit={'kind':'count','unit':'people','multiplier':'1','evidence':fact['evidence']})
    second=deepcopy(fact);second['id']='count2';second['unit']['multiplier']='1000'
    graph['data_facts'].extend([fact,second])
    result=enrich(schema,graph)
    assert {f['unit']['multiplier'] for f in result['data_facts'] if f['predicate']=='count'}=={'1','1000'}
    assert enrich(schema,result)==result


def test_inverse_and_class_equivalence_are_effective_from_either_side():
    schema,graph,_=fixture()
    graph['object_facts'][0].update(subject='c',predicate='home',object='g')
    result=enrich(schema,graph)
    assert any(f['subject']=='g' and f['predicate']=='homeOf' and f['object']=='c' for f in result['object_facts'])
    assert s.subclass('Club','Association',schema) and s.subclass('Association','Club',schema)
    selected,_=dispatch('lookup_entities',{'entity_types':['Association']},schema,{
        **graph,'entities':[{**e,'class_id':'Club'} if e['id']=='c' else e for e in graph['entities']]})
    assert [e['id'] for e in selected['entities']]==['c']


def test_frozen_composed_function_uses_axioms_without_mutating_graph():
    schema,graph,_=fixture();before=deepcopy(graph)
    selected,_=dispatch('lookup_entities',{'entity_types':['Club'],'property_filters':{'name':'Club A'}},schema,graph)
    assert [e['id'] for e in selected['entities']]==['c']
    ev=schema['classes'][0]['evidence']
    fn=s.FunctionDef.model_validate(dict(id='homeOfNamedClub',label='Home of named club',description='Reusable source query',
        evidence=ev,parameters=[],steps=[
            {'id':'club','operator':'lookup_entities','arguments':{'entity_types':['Club'],'property_filters':{'name':'Club A'}}},
            {'id':'ids','operator':'select_ids','arguments':{'items':{'$step':'club'}}},
            {'id':'ground','operator':'traverse_relations','arguments':{'start_entity_ids':{'$step':'ids'},
                'relation_types':['home'],'include_starting_entities':False}},
            {'id':'groundIds','operator':'select_ids','arguments':{'items':{'$step':'ground'}}}],
        output_step='groundIds',output_kind='list',answer_ready=False,
        schema_dependencies=['Club','name','home'])).model_dump()
    result=run_function(fn,{},schema,graph)
    assert result['value']==['g']
    assert graph==before


def test_owl_axioms_annotations_and_type_export(tmp_path):
    schema,graph,_=fixture();owl=export_schema(schema,tmp_path/'schema.owl')
    assert (s.NS.Club,OWL.equivalentClass,s.NS.Association) in owl or (s.NS.Association,OWL.equivalentClass,s.NS.Club) in owl
    assert (s.NS.home,OWL.inverseOf,s.NS.homeOf) in owl
    assert (s.NS.home,RDFS.subPropertyOf,s.NS.uses) in owl
    assert (s.NS.officialName,RDFS.subPropertyOf,s.NS.name) in owl
    assert str(owl.value(s.NS.home,RDFS.comment))=='Source-grounded home'
    assert json.loads(str(owl.value(s.NS.home,s.NS.sourceEvidence)))['source_id']=='text'
    annotated=list(owl.subjects(OWL.annotatedProperty,OWL.inverseOf))
    assert annotated and owl.value(annotated[0],s.NS.sourceEvidence)
    rdf=export_graph(schema,graph,tmp_path/'graph.ttl')
    club=next(rdf.subjects(RDF.type,s.NS.Association))
    assert (club,RDF.type,s.NS.Club) in rdf and (club,RDF.type,s.NS.Team) in rdf
    assert (club,s.NS.home,None) in rdf


def test_real_hermit_checks_new_axioms_and_equivalence_conflict(tmp_path):
    schema,_,_=fixture();path=tmp_path/'schema.owl';export_schema(schema,path)
    report=reason(path)
    assert report['status']=='passed',report
    schema['constraints'].append(dict(id='badDisjoint',label='Contradiction',description='Equivalent classes cannot be disjoint and satisfiable',
        evidence=schema['classes'][0]['evidence'],origin='modeling_inference',kind='disjoint_classes',
        class_id='Association',other_class='Club',property_id=None,count=None,filler_class=None))
    export_schema(schema,path);report=reason(path)
    assert report['status']=='unsatisfiable_classes',report
    assert str(s.NS.Club) in report['unsatisfiable_classes']
