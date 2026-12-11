from copy import deepcopy
import json

import pytest

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.grounding_v6 import canonical_date, country_code, evidenced_unit, ground_numeric_arguments
from fibo_hybridqa.program_contract_v6 import validate_program
from fibo_hybridqa.relation_scope_v6 import qualifier_collisions
from fibo_hybridqa.function_catalog_policy_v6 import exercise
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.ontology_evaluation_v6 import validate_review
from fibo_hybridqa.ontology_evaluation_v6 import review
from test_ontology_evaluation_v6 import fixture, diagnosis
from test_slot_candidates_v6 import function, Client


@pytest.mark.parametrize('raw,expected', [('1 November 1996','1996-11-01'),
    ('November 1, 1996','1996-11-01'),('1996-11-01','1996-11-01'),
    ('01/02/1996',None),('November 1996',None),('31 February 1996',None)])
def test_complete_dates_only(raw, expected):
    assert canonical_date(raw) == expected


def test_iso_country_aliases_are_not_arbitrary_fuzzy_matches():
    assert country_code('U.S.A.') == country_code('United States') == 'USA'
    assert country_code('G.B.') == country_code('United Kingdom') == 'GBR'
    assert country_code('United Soccer Club') is None


def test_source_quantities_keep_reported_values_and_evidence():
    money = {'value':'111.9','evidence':[{'source_id':'p','quote':'annual revenue of $ 111.9m'}]}
    unit = evidenced_unit(money, {'semantic_role':'financial_amount'})
    assert unit['kind']=='currency' and unit['unit']=='$' and unit['multiplier']=='1000000'
    assert unit['evidence']==money['evidence'] and money['value']=='111.9'
    count = {'value':'1257','evidence':[{'source_id':'p','quote':'1,257 professional club matches'}]}
    assert evidenced_unit(count, {'semantic_role':'career_match_count'})['kind']=='count'
    assert evidenced_unit(count, {'semantic_role':'unspecified'}) is None
    money['value']='999'
    assert evidenced_unit(money, {'semantic_role':'financial_amount'}) is None


def test_numeric_query_scale_is_grounded_once_and_not_guessed():
    schema={'data_properties':[{'id':'amount','numeric_role':'quantity','semantic_role':'financial_amount'}]}
    fn={'steps':[{'operator':'filter_numeric','arguments':{'conditions':[{'field':'amount','equals':{'$param':'revenue'}}]}}]}
    binding={'slots':{'revenue':{'evidence':'111.9'}}}
    args, audit=ground_numeric_arguments(fn,{'revenue':111.9},binding,'revenue of $ 111.9m',schema)
    assert args['revenue']==111900000 and audit[0]['original']==111.9
    again, audit=ground_numeric_arguments(fn,args,binding,'revenue of $ 111.9m',schema)
    assert again==args and audit==[]
    assert ground_numeric_arguments(fn,{'revenue':111.9},binding,'revenue of 111.9',schema)[0]['revenue']==111.9


def test_static_contract_rejects_record_output_and_id_projection():
    fn=function(); fn['output_step']='filtered'
    with pytest.raises(ValueError,match='PROGRAM_OUTPUT'):validate_program(fn)
    fn=function(); fn['steps'].insert(2,{'id':'ids','operator':'select_ids','arguments':{'items':{'$step':'filtered'}}})
    fn['steps'][-1]={'id':'names','operator':'project_properties','arguments':{'entities':{'$step':'ids'},'property_names':['region']}}
    with pytest.raises(ValueError,match='needs entity/record rows, got ids'):validate_program(fn)


def test_explicit_negative_test_does_not_block_an_executable_function(tmp_path):
    schema,graph=fixture();fn=function()
    tests=[{'function_id':fn['id'],'arguments':{'region':'Southern Europe'},'purpose':'positive','expectation':'nonempty'},
           {'function_id':fn['id'],'arguments':{'region':'absent'},'purpose':'negative','expectation':'empty'}]
    result=exercise(None,'',schema,graph,[fn],tests,tmp_path)
    assert [r['status'] for r in result]==['passed','passed']
    assert result[1]['result']['empty'] is True
    tests[1]['expectation']='nonempty'
    assert exercise(None,'',schema,graph,[fn],tests,tmp_path)[1]['status']=='failed'


def test_missing_projection_is_not_a_nonempty_answer(tmp_path):
    schema,graph=fixture();fn=function()
    schema['data_properties'].append({**schema['data_properties'][0],'id':'missing'})
    fn['steps'].insert(2,{'id':'projected','operator':'project_properties','arguments':{
        'entities':{'$step':'filtered'},'property_names':['missing']}})
    fn['steps'][-1]['arguments']['items']={'$step':'projected'}
    fn['steps'][-1]['arguments']['field']='missing'
    with pytest.raises(ValueError,match='MISSING_VALUE'):
        run_function(fn,{'region':'Southern Europe'},schema,graph)
    fn['answer_ready']=False
    rows=exercise(None,'',schema,graph,[fn],[{'function_id':fn['id'],
        'arguments':{'region':'Southern Europe'},'expectation':'nonempty'}],tmp_path)
    assert rows[0]['status']=='failed' and rows[0]['result']['value']==[None]


def test_retry_receives_the_rejected_structured_program(tmp_path):
    class Output(s.Strict):ok:bool
    class Backend(Client):
        def complete(self,prompt,payload):
            self.requests.append(payload)
            if len(self.requests)==1:return '{"ok":false}',{},'stop'
            assert payload['previous_invalid_response']=={'ok':False}
            assert payload['validation_feedback']=='fix ok'
            return '{"ok":true}',{},'stop'
    def validate(value):
        if not value['ok']:raise ValueError('fix ok')
        return value
    backend=Backend()
    assert s.invoke(backend,'',{},Output,validate,tmp_path)[0]['ok']
    assert len(backend.requests)==2


def test_shared_relation_years_cannot_be_declared_nonblocking():
    schema, graph=fixture()
    schema['data_properties'][0].update(id='win_year',semantic_role='event_year')
    graph['data_facts']=[{'id':'y1','subject':'cup','predicate':'win_year','value':1984,'evidence':[{'source_id':'p1'}]},
                         {'id':'y2','subject':'cup','predicate':'win_year','value':2015,'evidence':[{'source_id':'p2'}]}]
    graph['object_facts']=[{'id':'r1','subject':'team1','predicate':'won','object':'cup','evidence':[{'source_id':'p1'}]},
                           {'id':'r2','subject':'team2','predicate':'won','object':'cup','evidence':[{'source_id':'p2'}]}]
    fn=function();fn['steps'][-1]['arguments']['field']='win_year'
    obligations=qualifier_collisions(schema,graph,[fn])
    assert obligations[0]['blocks_answer_path']
    with pytest.raises(ValueError,match='RELATION_QUALIFIER_COLLISION'):
        validate_review(diagnosis(),{'text':'Teams'},{'agent_trace':{}},schema,[],obligations=obligations)
    # Event nodes bind each participant to its own year; no shared-object ambiguity.
    graph['data_facts'][1]['subject']='another_event'
    assert qualifier_collisions(schema,graph,[fn])==[]


def test_non_executable_suggestions_are_flagged_and_never_executed():
    schema,_=fixture();d=diagnosis();d['suggestions'][0]['delta']={'steps':[{'operator':'map_values'}]}
    checked=validate_review(d,{'text':'Teams'},{'agent_trace':{}},schema,[])
    assert 'NOT_EXECUTABLE' in checked['suggestions'][0]['validation_notes'][0]
    from fibo_hybridqa.function_models_v4 import FunctionStep
    with pytest.raises(ValueError):FunctionStep.model_validate({'id':'bad','operator':'map_values','arguments':{}})


def test_network_failures_do_not_consume_output_validation_budget(tmp_path,monkeypatch):
    import httpx
    class Output(s.Strict):ok:bool
    class Backend(Client):
        def complete(self,prompt,payload):
            self.requests.append(payload)
            if len(self.requests)==1:return '{"ok":false}',{},'stop'
            if len(self.requests) in (2,3):raise httpx.ConnectError('temporary')
            assert payload['previous_invalid_response']=={'ok':False}
            return '{"ok":true}',{},'stop'
    def validate(value):
        if not value['ok']:raise ValueError('repair output')
        return value
    monkeypatch.setattr(s.time,'sleep',lambda _:None)
    backend=Backend()
    assert s.invoke(backend,'',{},Output,validate,tmp_path)[0]['ok']
    assert len(backend.requests)==4


def test_proxy_is_application_scoped_for_both_protocols():
    from fibo_hybridqa.model_client_v4 import ModelClient
    for protocol in ('openai','anthropic'):
        client=ModelClient({'OPENAI_API_KEY':'test-key','OPENAI_MODEL':'test',
            'OPENAI_BASE_URL':'https://example.invalid/v1','LLM_PROTOCOL':protocol,
            'LLM_HTTP_PROXY':'http://127.0.0.1:7897'})
        try:
            http=client.client if protocol=='anthropic' else client.client._client
            assert any(getattr(transport._pool,'_proxy_url',None) is not None
                       for transport in http._mounts.values() if transport is not None)
        finally:client.close()


def test_judge_accepts_real_artifact_pointers_and_rejects_fake_paths(monkeypatch,tmp_path):
    schema,graph=fixture();fn=function()
    record={'graph':graph,'functions':[],'function_candidates':[fn],
            'tests':[{'function_id':fn['id'],'arguments':{},'answers_question':True,'status':'passed',
                      'result':{'trace':[{'step_id':'club','operator':'lookup_entities','value':{}}]}}],
            'trace':{'events':[
                {'turn':1,'observation':{'value':1,'trace':[{'step_id':'lookup'}],'parameter_extraction':{
                    'query_extraction':{'slots':{'pay_record':{'value':'record'}}}}}},
                {'turn':2,'action':{'action':'finish'},'observation':{}}]},'metrics':{}}
    def invoke(client,prompt,payload,model,validator,cache):
        model_schema=model.model_json_schema()
        assert 'execution_refs' in model_schema['$defs']['Issue']['properties']
        assert 'agent_trace' in payload['review_contract']['execution_refs']
        d=diagnosis();d['issues'][0]['execution_refs']=['/trajectory/function_tests/0/result/trace/0']
        assert validator(d)
        d=diagnosis();d['issues'][0]['execution_refs']=['/schema/functions']
        assert validator(d)['issues'][0]['execution_refs']==['/functions']
        d=diagnosis();d['issues'][0]['execution_refs']=['/evaluation/reference_answer']
        assert validator(d)['issues'][0]['execution_refs']==['/training_reference']
        d=diagnosis();d['issues'][0]['execution_refs']=[
            '/trajectory/agent_trace/events/0/observation/parameter_extraction/slots/pay_record/value']
        assert validator(d)['issues'][0]['execution_refs']==[
            '/trajectory/agent_trace/events/0/observation/parameter_extraction/query_extraction/slots/pay_record/value']
        d=diagnosis();d['issues'][0]['execution_refs']=['/trajectory/agent_trace/events/0/observation/result/value']
        assert validator(d)['issues'][0]['execution_refs']==['/trajectory/agent_trace/events/0/observation/value']
        d=diagnosis();d['issues'][0]['execution_refs']=['/trajectory/agent_trace/events/0/observation/function_trace/0']
        assert validator(d)['issues'][0]['execution_refs']==['/trajectory/agent_trace/events/0/observation/trace/0']
        d=diagnosis();d['issues'][0]['execution_refs']=['/trajectory/agent_trace/events/1/observation/function_trace/0']
        assert validator(d)['issues'][0]['execution_refs']==['/trajectory/agent_trace/events/0/observation/trace/0']
        d=diagnosis();d['issues'][0]['execution_refs']=['/trajectory/function_candidates/0/steps/0']
        assert validator(d)
        d['issues'][0]['execution_refs']=['/trajectory/function_candidates/99/steps/0']
        with pytest.raises(ValueError,match='unknown execution_refs'):validator(d)
        d['issues'][0]['execution_refs']=['/review_contract/reference_policy']
        with pytest.raises(ValueError,match='unknown execution_refs'):validator(d)
        d=diagnosis();d['issues'][0]['execution_refs']=['/graph/data_facts/d']
        assert validator(d)['issues'][0]['execution_refs']==['graph:data_facts:d']
        d=diagnosis();d['issues'][0]['execution_refs']=['agent_trace']
        d['issues'][0]['evidence']=[{'source_id':'missing','quote':'not in material'}]
        assert validator(d)['issues'][0]['evidence']==[]
        d['issues'][0]['execution_refs']=['graph:data_facts:d']
        return validator(d),'key'
    monkeypatch.setattr(s,'invoke',invoke)
    assert review(None,'',{},'Question',{},schema,record,{}, {},{'text':'Teams'},tmp_path/'cache',tmp_path/'review')
    rows=json.loads((tmp_path/'review/reference_normalizations.json').read_text())
    assert {row['requested_ref'] for row in rows} == {
        '/schema/functions',
        '/evaluation/reference_answer',
        '/trajectory/agent_trace/events/0/observation/parameter_extraction/slots/pay_record/value',
        '/trajectory/agent_trace/events/0/observation/result/value',
        '/trajectory/agent_trace/events/0/observation/function_trace/0',
        '/trajectory/agent_trace/events/1/observation/function_trace/0',
        '/graph/data_facts/d'}
    rejected=json.loads((tmp_path/'review/evidence_rejections.json').read_text())
    assert rejected[0]['reason']=='unknown_source_id'


def test_cached_program_rejected_by_new_validator_is_repaired(tmp_path):
    class Output(s.Strict):ok:bool
    client=Client()
    class Backend(Client):
        def complete(self,prompt,payload):
            self.requests.append(payload)
            assert payload['previous_invalid_response']=={'ok':False}
            return '{"ok":true}',{},'stop'
    backend=Backend()
    value={'output_schema':Output.model_json_schema()}
    config=[backend.env.get('OPENAI_MODEL'),backend.protocol,backend.env.get('OPENAI_BASE_URL'),backend.env.get('LLM_MAX_TOKENS'),backend.env.get('LLM_THINKING')]
    key=s.digest(['',value,config])
    s.save(tmp_path/(key+'.json'),{'response':{'ok':False}})
    def validate(v):
        if not v['ok']:raise ValueError('new contract')
        return v
    assert s.invoke(backend,'',{},Output,validate,tmp_path)[0]['ok']
    assert len(backend.requests)==1 and (tmp_path/('rejected-cache-'+key+'.json')).exists()


def test_relation_fields_are_not_silently_used_as_literal_property_filters():
    schema,_=fixture();schema['object_properties']=[{'id':'playsFor'}]
    fn=function();fn['steps'][0]['arguments']['property_filters']={'playsFor':{'$param':'region'}}
    with pytest.raises(ValueError,match='property_filters accepts data properties only'):
        validate_program(fn,schema)
