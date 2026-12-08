import json
from pathlib import Path
import sys
import pytest
from pydantic import BaseModel
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import experiment_data_hybridqa_v1 as data
import run_hybridqa_function_v6 as driver
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient


def test_role_budget_is_configurable_and_defaults_are_role_specific(monkeypatch):
    monkeypatch.setattr(data,'dotenv_values',lambda p:{'OPENAI_API_KEY':'test-key','LLM_MAX_TOKENS':'98304'})
    assert data.role_environment('main')['LLM_MAX_TOKENS']=='98304'
    monkeypatch.setattr(data,'dotenv_values',lambda p:{'OPENAI_API_KEY':'test-key'})
    assert data.role_environment('main')['LLM_MAX_TOKENS']=='65536'
    assert data.role_environment('judge')['LLM_MAX_TOKENS']=='6000'


def test_truncation_is_preserved_and_propagates_without_scoring(tmp_path,monkeypatch):
    class Payload(BaseModel):ok:bool
    class Client:
        env={'OPENAI_MODEL':'test','OPENAI_BASE_URL':'https://test.invalid','LLM_MAX_TOKENS':'65536'}
        protocol='openai'
        calls=0
        def complete(self,*args):
            self.calls+=1
            return '{"ok":',{'completion_tokens':65536},'length'
    client=Client()
    with pytest.raises(s.ModelOutputTruncatedError,match='65536'):
        s.invoke(client,'prompt',{},Payload,lambda v:v,tmp_path)
    assert client.calls==1
    record=json.loads(next(tmp_path.glob('failed-*.json')).read_text(encoding='utf-8'))
    assert record['status']=='output_truncated_unscored'
    assert record['attempts'][0]['output_token_budget']=='65536'
    def fail(*args,**kwargs):raise s.ModelOutputTruncatedError('Stop before QA scoring')
    monkeypatch.setattr(driver,'_evaluate',fail)
    with pytest.raises(s.ModelOutputTruncatedError):
        driver.evaluate(None,{},tmp_path,{}, {},{},[],{},None,None,tmp_path)
    assert not (tmp_path/'evaluation.json').exists()


def test_large_budget_and_timeout_reach_go_request_without_network():
    import httpx
    from openai import OpenAI
    client=ModelClient({'OPENAI_API_KEY':'test-key','OPENAI_MODEL':'deepseek-v4.1-flash',
        'OPENAI_BASE_URL':'https://opencode.ai/inference/go/openai/v1',
        'LLM_MAX_TOKENS':'65536','LLM_REQUEST_TIMEOUT_SECONDS':'900'})
    assert client.client.timeout.read==900
    client.client.close()
    def handle(request):
        assert json.loads(request.content)['max_tokens']==65536
        assert json.loads(request.content)['stream'] is True
        events=[{'choices':[{'index':0,'delta':{'content':'{}'},'finish_reason':'stop'}]},
                {'choices':[],'usage':{'prompt_tokens':10,'completion_tokens':2,'total_tokens':12}}]
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
            content=''.join('data: '+json.dumps(e)+'\n\n' for e in events)+'data: [DONE]\n\n')
    client.client=OpenAI(api_key='test-key',base_url=client.url,
        http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    try:assert client.complete('test',{})[0]=='{}'
    finally:client.close()
