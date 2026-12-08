import json
import httpx
from openai import OpenAI
from fibo_hybridqa.model_client_v4 import ModelClient


def test_go_openai_headers_stable_session_thinking_and_budget():
    env={'OPENAI_API_KEY':'test-key','OPENAI_BASE_URL':'https://opencode.ai/inference/go/openai/v1',
        'OPENAI_MODEL':'deepseek-v4.1-flash','LLM_THINKING':'disabled','LLM_MAX_TOKENS':'16000'}
    c=ModelClient(env);session=c.go_headers['x-opencode-session'];seen=[]
    assert c.client.timeout.read==300 and c.client.max_retries==0
    c.client.close()
    def handle(request):
        assert request.url.path=='/inference/go/openai/v1/chat/completions'
        assert request.headers['User-Agent']=='FiboHybridQA/1.0'
        assert request.headers['x-opencode-session']==session
        body=json.loads(request.content);assert body['thinking']=={'type':'disabled'}
        assert body['max_tokens']==16000 and body['response_format']=={'type':'json_object'}
        seen.append(body)
        return httpx.Response(200,json={'id':'test','created':0,'object':'chat.completion','model':env['OPENAI_MODEL'],
            'choices':[{'index':0,'message':{'role':'assistant','content':'{}'},'finish_reason':'stop'}]})
    c.client=OpenAI(api_key='test-key',base_url=env['OPENAI_BASE_URL'],http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    try:
        assert c.complete('system',{'task':'a'})[0]=='{}'
        assert c.complete('system',{'task':'b'})[2]=='stop'
        assert len(seen)==2
    finally:c.close()


def test_go_anthropic_headers_and_endpoint():
    env={'OPENAI_API_KEY':'test-key','OPENAI_BASE_URL':'https://opencode.ai/inference/go/anthropic/v1',
        'OPENAI_MODEL':'qwen3.8-flash','LLM_THINKING':'disabled','LLM_MAX_TOKENS':'6000'}
    c=ModelClient(env);assert c.client.headers['x-opencode-session']==c.go_headers['x-opencode-session']
    assert c.client.timeout.read==300
    c.client.close()
    def handle(request):
        assert request.url.path=='/inference/go/anthropic/v1/messages'
        assert request.headers['x-opencode-session']==c.go_headers['x-opencode-session']
        assert request.headers['User-Agent']=='FiboHybridQA/1.0'
        body=json.loads(request.content);assert body['thinking']=={'type':'disabled'}
        assert body['max_tokens']==6000
        return httpx.Response(200,json={'content':[{'type':'text','text':'{}'}],'stop_reason':'end_turn'})
    c.client=httpx.Client(headers=c.go_headers,transport=httpx.MockTransport(handle))
    try:assert c.complete('system',{})==('{}',None,'stop')
    finally:c.close()


def test_other_providers_do_not_get_go_headers():
    c=ModelClient({'OPENAI_API_KEY':'test-key','OPENAI_BASE_URL':'https://provider.invalid/v1','OPENAI_MODEL':'test'})
    try:assert not c.is_opencode_go and c.go_headers=={}
    finally:c.close()
