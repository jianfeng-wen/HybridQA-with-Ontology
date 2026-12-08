from copy import deepcopy
from pathlib import Path
import sys
import pytest
from pydantic import ValidationError
from rdflib import RDF,RDFS,OWL
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import schema_policy_v3 as p
from fibo_hybridqa.owl_export_v3_policy import export_schema,export_graph
from fibo_hybridqa.graph_policy_v3 import enrich

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from fibo_hybridqa.reasoner_policy_v3 import reason
import run_hybridqa_function_v3 as driver

MATERIAL={'header':'Player Winners Runners-up'}
EVIDENCE=[{'source_id':'header','quote':'Player'}]


def fixture():
    def cls(cid,qb=None):return {'id':cid,'label':cid,'description':'Source-supported concept',
        'evidence':EVIDENCE,'parents':[],'primary_key':[],'qb_class':qb}
    schema={'classes':[cls('Record','Observation'),cls('Player')],'object_properties':[
        {'id':'recordPlayer','label':'player','description':'The observed player','evidence':EVIDENCE,
         'domain':'Record','range':'Player','semantic_role':'observed_player','qb_role':'dimension'}],
        'data_properties':[{'id':'winCount','label':'winners count','description':'Number of wins',
            'evidence':EVIDENCE,'domain':'Record','datatype':'integer','numeric_role':'quantity',
            'semantic_role':'winning_outcome_count','qb_role':'measure'}],'constraints':[]}
    return p.Schema.model_validate(schema).model_dump()


def constraint(kind='exact_cardinality',prop='winCount',**extras):
    if kind in ('min_cardinality','max_cardinality','exact_cardinality'):extras.setdefault('count',1)
    return p.ConstraintDef.model_validate({'id':'C_'+kind,'label':kind,'description':'Source-supported rule',
        'evidence':EVIDENCE,'kind':kind,'class_id':'Record','property_id':prop,**extras}).model_dump()


def test_tbox_patch_rejects_abox_and_sample_value_concepts():
    with pytest.raises(ValidationError):p.Patch.model_validate({'rationale':'bad','entities':[{'id':'Bibo'}]})
    schema=fixture();bad=deepcopy(schema['classes'][1]);bad.update(id='Bibo',label='Bibo')
    patch=p.Patch(classes_upsert=[bad],rationale='Example').model_dump()
    sample={'column_header_rows':[{'cells':[{'text':'Player'}]}],'sample_rows':[{'cells':[{'text':'Bibo'}]}]}
    with pytest.raises(ValueError,match='Example cell value'):p.tbox_sample_guard(schema,patch,sample)
    bad.update(id='Player2019',label='Dated player');patch=p.Patch(classes_upsert=[bad],rationale='bad').model_dump()
    with pytest.raises(ValueError,match='concrete year'):p.tbox_sample_guard(schema,patch,sample)


def test_duplicate_properties_reuse_or_declare_equivalence():
    schema=fixture();other=deepcopy(schema['data_properties'][0]);other.update(id='anotherWinCount',label='number of titles')
    schema['data_properties'].append(other)
    with pytest.raises(ValueError,match='Duplicate semantic property'):p.check_schema(schema,MATERIAL)
    other['equivalent_properties']=['winCount']
    assert p.check_schema(schema,MATERIAL)['data_properties'][1]['id']=='anotherWinCount'
    other['semantic_role']='runners_up_count'
    with pytest.raises(ValueError,match='same domain'):p.check_schema(schema,MATERIAL)


def test_identical_labels_with_different_domains_are_not_equivalent():
    schema=fixture();other=deepcopy(schema['data_properties'][0]);other.update(id='playerWins',domain='Player',qb_role=None)
    schema['data_properties'].append(other)
    assert len(p.check_schema(schema,MATERIAL)['data_properties'])==2
    other['equivalent_properties']=['winCount']
    with pytest.raises(ValueError,match='same domain'):p.check_schema(schema,MATERIAL)


def test_qb_reuse_rejects_measures_on_players_and_numeric_identifiers():
    schema=fixture();schema['data_properties'][0]['domain']='Player'
    with pytest.raises(ValueError,match='Observation subtype'):p.check_schema(schema,MATERIAL)
    schema=fixture();schema['object_properties'][0]['qb_role']='measure'
    with pytest.raises(ValueError,match='numeric Data Cube measure'):p.check_schema(schema,MATERIAL)
    schema=fixture();schema['data_properties'][0]['numeric_role']='identifier'
    with pytest.raises(ValueError,match='identifier, not'):p.check_schema(schema,MATERIAL)


def graph_fixture():
    return {'entities':[{'id':'R1','class_id':'Record','label':'Observation','evidence':EVIDENCE},
        {'id':'P1','class_id':'Player','label':'Player','evidence':EVIDENCE}],
        'object_facts':[], 'data_facts':[{'id':'F1','subject':'R1','predicate':'winCount','value':'3',
        'unit':{'kind':'count','unit':'wins','multiplier':'1','evidence':EVIDENCE},'evidence':EVIDENCE}]}


def test_equivalent_properties_are_executable_and_keep_provenance():
    schema=fixture();other=deepcopy(schema['data_properties'][0]);other.update(id='titleCount',equivalent_properties=['winCount'])
    schema['data_properties'].append(other);p.check_schema(schema,MATERIAL)
    graph=enrich(schema,graph_fixture())
    assert len(graph['data_facts'])==2
    assert graph['data_facts'][1]['predicate']=='titleCount'
    assert graph['data_facts'][1]['evidence']==graph['data_facts'][0]['evidence']
    assert graph['equivalence_derivations'][0]['source_fact_id']=='F1'


def test_existential_and_cardinality_gaps_are_reported_without_fabrication():
    schema=fixture();schema['constraints']=[constraint(),constraint('some_values_from','recordPlayer',filler_class='Player')]
    p.check_schema(schema,MATERIAL);graph=graph_fixture()
    issues=p.graph_constraint_issues(schema,graph)
    assert [i['kind'] for i in issues]==['some_values_from']
    assert issues[0]['mode']=='closed_world_diagnostic' and graph['object_facts']==[]
    graph['data_facts']=[]
    assert len(p.graph_constraint_issues(schema,graph))==2
    schema['constraints']=[constraint('all_values_from','recordPlayer',filler_class='Player')]
    assert p.graph_constraint_issues(schema,graph)==[]  # universal restriction does not require existence


def test_real_owl_axioms_and_local_qb_are_loaded_by_hermit(tmp_path):
    schema=fixture();other=deepcopy(schema['data_properties'][0]);other.update(id='titleCount',equivalent_properties=['winCount'])
    schema['data_properties'].append(other)
    schema['constraints']=[constraint(),constraint('some_values_from','recordPlayer',filler_class='Player'),
                          constraint('all_values_from','recordPlayer',filler_class='Player')]
    p.check_schema(schema,MATERIAL)
    path=tmp_path/'schema.owl';g=export_schema(schema,path)
    assert (s.NS.titleCount,OWL.equivalentProperty,s.NS.winCount) in g
    assert (s.NS.Record,RDFS.subClassOf,p.QB.Observation) in g
    assert (s.NS.winCount,RDF.type,p.QB.MeasureProperty) in g
    assert list(g.triples((None,OWL.cardinality,None)))
    assert list(g.triples((None,OWL.someValuesFrom,None)))
    assert list(g.triples((None,OWL.allValuesFrom,None)))
    assert not list(g.triples((None,OWL.imports,None)))
    assert not list(g.triples((None,RDF.type,s.NS.Record)))
    assert reason(path)['status']=='passed'


def test_hermit_detects_new_constraint_contradiction(tmp_path):
    schema=fixture();schema['constraints']=[constraint(),constraint('max_cardinality',count=0)]
    schema['constraints'][0]['count']=1
    p.check_schema(schema,MATERIAL);path=tmp_path/'contradiction.owl';export_schema(schema,path)
    result=reason(path)
    assert result['status']=='unsatisfiable_classes' and any('Record' in c for c in result['unsatisfiable_classes'])


def test_full_graph_export_contains_actual_data_cube_structure(tmp_path):
    schema=fixture();schema['constraints']=[];graph=graph_fixture()
    g=export_graph(schema,graph,tmp_path/'graph.ttl')
    assert list(g.triples((None,RDF.type,p.QB.Observation)))
    assert list(g.triples((None,p.QB.dataSet,None)))
    assert list(g.triples((None,p.QB.structure,None)))
    assert list(g.triples((None,p.QB.measure,s.NS.winCount)))


def test_v3_protocol_pins_local_qb_and_preserves_old_entrypoints():
    protocol=driver.inference_protocol()
    assert protocol['local_qb_sha256']==p.qb_packet()['sha256']
    assert driver.EXPERIMENT.name=='hybridqa_football_tbox_v3'
    assert driver.PROMPTS.name=='function_pipeline_hybridqa_v3'


def test_existing_graph_validator_accepts_extended_schema_without_abox_in_draft():
    schema=fixture();graph=graph_fixture()
    assert s.check_graph(graph,schema,MATERIAL)['entities']==graph['entities']
    assert set(p.Patch.model_fields)=={'classes_upsert','object_properties_upsert',
        'data_properties_upsert','constraints_upsert','remove_ids','rationale'}


def test_constraint_gap_prevents_function_adoption():
    from fibo_hybridqa.acceptance_policy_v3 import acceptance_gate
    schema=fixture();before=graph_fixture();candidate=deepcopy(before)
    candidate['constraint_issues']=[{'code':'SCHEMA_CONSTRAINT','constraint_id':'missing_player'}]
    score={'em':1,'f1':1};tests=[{'answers_question':True,'arguments':None,'semantic_status':'passed'}]
    gate=acceptance_gate(schema,schema,before,candidate,score,score,tests,[],True)
    assert gate['function_status']=='pending' and gate['constraint_issues']
