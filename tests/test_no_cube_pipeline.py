from copy import deepcopy
from pathlib import Path
import sys
import pytest
from pydantic import ValidationError
from rdflib import RDF,OWL
from fibo_hybridqa import schema_policy_v4 as policy
from fibo_hybridqa import requirements_v4 as requirements
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.owl_export_v4_policy import export_schema,export_graph
from fibo_hybridqa.reasoner_policy_v3 import reason
from test_schema_policy_v3 import fixture,graph_fixture,constraint,MATERIAL

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_hybridqa_function_v4 as driver


def plain_schema():
    schema=fixture()
    for c in schema['classes']:c.pop('qb_class')
    for group in ('object_properties','data_properties'):
        for p in schema[group]:p.pop('qb_role')
    return schema


def test_disabled_pipeline_never_reads_qb_and_exports_no_cube(tmp_path,monkeypatch):
    original=Path.read_bytes
    def guarded(path):
        if path.name=='qb.ttl':raise AssertionError('Disabled pipeline read qb.ttl')
        return original(path)
    monkeypatch.setattr(Path,'read_bytes',guarded)
    schema=plain_schema();schema['constraints']=[constraint()]
    policy.check_schema(schema,MATERIAL)
    owl=export_schema(schema,tmp_path/'schema.owl')
    graph=export_graph(schema,graph_fixture(),tmp_path/'graph.ttl')
    for g in [owl,graph]:
        assert not any('http://purl.org/linked-data/cube' in str(x) for t in g for x in t)
        assert not list(g.triples((None,OWL.imports,None)))
    assert reason(tmp_path/'schema.owl')['status']=='passed'
    assert driver.inference_protocol()['data_cube_enabled'] is False


def test_new_schema_contract_excludes_cube_fields():
    schema=plain_schema();assert policy.Schema.model_validate(schema)
    schema['classes'][0]['qb_class']='Observation'
    with pytest.raises(ValidationError):policy.Schema.model_validate(schema)
    schema=plain_schema();schema['data_properties'][0]['qb_role']='measure'
    with pytest.raises(ValidationError):policy.Schema.model_validate(schema)


def test_equivalence_and_expressive_constraints_are_retained(tmp_path):
    schema=plain_schema();alias=deepcopy(schema['data_properties'][0])
    alias.update(id='titleCount',equivalent_properties=['winCount']);schema['data_properties'].append(alias)
    schema['constraints']=[constraint(),constraint('some_values_from','recordPlayer',filler_class='Player')]
    policy.check_schema(schema,MATERIAL);g=export_schema(schema,tmp_path/'schema.owl')
    assert (s.NS.titleCount,OWL.equivalentProperty,s.NS.winCount) in g
    assert list(g.triples((None,OWL.cardinality,None))) and list(g.triples((None,OWL.someValuesFrom,None)))
    assert policy.graph_constraint_issues(schema,graph_fixture())[0]['kind']=='some_values_from'


def test_requirement_packet_no_longer_supplies_external_vocabulary(monkeypatch,tmp_path):
    from experiment_data_hybridqa_v1 import load_inputs
    sources,qs,_,_=load_inputs();q=qs[0];seen={}
    def invoke(c,p,payload,model,validator,cache):seen.update(payload);return {},'key'
    monkeypatch.setattr(s,'invoke',invoke)
    requirements.analyze(None,'prompt','T',q['question'],sources[q['context_id']],tmp_path)
    assert set(seen)=={'task_description','round_sample'}
    assert driver.EXPERIMENT.name=='hybridqa_football_tbox_v4_no_cube'
    assert driver.PROMPTS.name=='function_pipeline_hybridqa_v4'
