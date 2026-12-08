import importlib.util
from pathlib import Path
import sys
import json
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from experiment_data_v5 import load_inputs,PREPARED,model_roles,role_environment
import run_function_experiment_v5 as driver


def test_new_split_sizes_and_context_content_isolation():
    manifest=json.loads((PREPARED/'selection_manifest.json').read_text(encoding='utf-8'))
    train=manifest['splits']['train']['selection'];test=manifest['splits']['test']['selection']
    assert len(train)==35 and len(test)==15
    for key in ('table_uid','raw_question_uid','content_sha256'):
        assert not {q[key] for q in train}&{q[key] for q in test}
    assert not {q['table_uid'] for q in train+test}&set(manifest['old_contexts_excluded'])


def test_prepared_sources_and_questions_exclude_answer_annotations():
    for split in ('train','test'):
        sources,questions,gold,_=load_inputs(split)
        assert len(questions)==(35 if split=='train' else 15)
        assert set(gold)=={q['id'] for q in questions}
        assert all(not {'answer','derivation','facts','mappings','consts'}&q.keys() for q in questions)
        assert all(set(s)=={'context_id','split','table','paragraphs'} for s in sources.values())


def test_role_manifest_contains_models_but_not_credentials():
    manifest=model_roles()
    assert manifest['judge']['model']=='qwen3.8-flash'
    assert 'deepseek' in manifest['main']['model'].lower()
    assert role_environment('judge')['OPENAI_API_KEY'] not in json.dumps(manifest)


def test_bad_model_graph_is_reported_to_judge_not_silently_successful(monkeypatch,tmp_path):
    def fail(*args,**kwargs):raise ValueError('missing period fact')
    monkeypatch.setattr(driver,'_evaluate',fail)
    result=driver.evaluate(None,{},tmp_path,{}, {},{},[],{}, {'kind':'diagnostic','answer':'1'},None,tmp_path)
    assert result['metrics']['em']==0 and result['trace']['abstained']
    assert 'missing period' in result['tests'][0]['error']


def test_agent_explicitly_receives_schema_and_f_without_mutating_either(monkeypatch,tmp_path):
    from fibo_hybridqa import schema_function_agent_v5 as agent
    schema={'classes':[{'id':'Metric','label':'metric','description':'a measured concept',
                        'evidence':[{'source_id':'p','quote':'metric'}]}],
            'object_properties':[],'data_properties':[],'constraints':[]}
    fn={'id':'readMetric','label':'read metric','description':'read value',
        'parameters':[],'output_kind':'numeric','answer_ready':True,'semantic_task':'lookup',
        'schema_dependencies':['Metric']}
    before=json.dumps([schema,fn],sort_keys=True);packets=[]
    def invoke(client,prompt,packet,*args):
        packets.append(packet)
        return ({'action':'call_function','function_id':'readMetric'} if len(packets)==1 else
                {'action':'finish','result_id':'result1'}),'request'
    monkeypatch.setattr(agent.s,'invoke',invoke)
    monkeypatch.setattr(agent,'call_from_question',lambda *args:({'function_id':'readMetric','answer_ready':True,
        'value':'1.234567890123456789','kind':'numeric','fact_ids':['fact1'],'trace':[]},{}))
    trace=agent.run_agent(None,'prompt','question',schema,{},tmp_path,functions=[fn])
    assert packets[0]['schema']['classes'][0]['id']=='Metric'
    assert packets[0]['functions'][0]['schema_dependencies']==['Metric']
    assert 'evidence' not in packets[0]['schema']['classes'][0]
    assert trace['answer']['value']=='1.234567890123456789'
    assert trace['events'][0]['schema_sha256']==packets[0]['schema_sha256']
    assert json.dumps([schema,fn],sort_keys=True)==before


def test_iso_date_export_remains_calendar_checked_and_hermit_compatible(tmp_path):
    from fibo_hybridqa import sequential_schema_v4 as schema_module
    from fibo_hybridqa.owl_export_v5 import export_schema,DATE
    from validate_schema_pilot import reason
    from rdflib import RDFS,XSD,URIRef
    common={'label':'report','description':'report','evidence':[{'source_id':'p','quote':'report'}]}
    schema=schema_module.Schema.model_validate({'classes':[{'id':'Report',**common}],
        'data_properties':[{'id':'reportDate','domain':'Report','datatype':'date',**common}]}).model_dump()
    rdf=export_schema(schema,tmp_path/'schema.owl')
    assert (URIRef(str(schema_module.NS)+'reportDate'),RDFS.range,DATE) in rdf
    assert not list(rdf.triples((None,RDFS.range,XSD.date)))
    assert schema['data_properties'][0]['datatype']=='date'
    assert reason(tmp_path/'schema.owl')['status']=='passed'
    with pytest.raises(ValueError):schema_module.checked_literal('2020-02-30','date')
