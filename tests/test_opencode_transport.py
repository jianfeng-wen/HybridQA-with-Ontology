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
        assert body['stream'] is True and body['stream_options']=={'include_usage':True}
        seen.append(body)
        events=[{'choices':[{'index':0,'delta':{'content':'{}'},'finish_reason':'stop'}]},
                {'choices':[],'usage':{'prompt_tokens':10,'completion_tokens':2,'total_tokens':12}}]
        body=''.join('data: '+json.dumps(e)+'\n\n' for e in events)+'data: [DONE]\n\n'
        return httpx.Response(200,headers={'content-type':'text/event-stream'},content=body)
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
        assert body['max_tokens']==6000 and body['stream'] is True
        events=[{'type':'message_start','message':{'usage':{'input_tokens':10,'output_tokens':0}}},
                {'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}},
                {'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'{}'}},
                {'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':2}},
                {'type':'message_stop'}]
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
                              content=''.join('event: '+e['type']+'\ndata: '+json.dumps(e)+'\n\n' for e in events))
    c.client=httpx.Client(headers=c.go_headers,transport=httpx.MockTransport(handle))
    try:assert c.complete('system',{})==('{}',{'input_tokens':10,'output_tokens':2},'stop')
    finally:c.close()


def test_other_providers_do_not_get_go_headers():
    c=ModelClient({'OPENAI_API_KEY':'test-key','OPENAI_BASE_URL':'https://provider.invalid/v1','OPENAI_MODEL':'test'})
    try:assert not c.is_opencode_go and c.go_headers=={}
    finally:c.close()
