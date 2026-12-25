"""Stream either API, returning only a complete response to the existing pipeline."""
import json
from copy import copy
import httpx
from urllib.parse import urlsplit
from uuid import uuid4
from .backend import ModelClient as OriginalClient


class ModelStreamError(httpx.RemoteProtocolError):
    """An HTTP 200 stream did not deliver a complete, accounted-for message."""


def sse_events(lines):
    """Decode SSE frames, not individual TCP chunks; tolerate pings/comments."""
    data = []
    for line in lines:
        if not line:
            if data:
                yield '\n'.join(data)
                data = []
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
    # A terminated line is not enough: require the SSE frame's blank separator.
    if data:
        raise ModelStreamError('Stream ended inside an SSE frame')


def stream_json(raw):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ModelStreamError('Stream contained invalid event JSON') from exc
    if not isinstance(value, dict):
        raise ModelStreamError('Stream event must be an object')
    if value.get('error') or value.get('type') == 'error':
        # Do not persist arbitrary provider messages, request content or secrets.
        raise ModelStreamError('Provider returned an error event inside HTTP 200')
    return value


def collect_openai(lines, on_text=None):
    text, usage, finish, done = [], None, None, False
    for raw in sse_events(lines):
        if raw.strip() == '[DONE]':
            done = True
            break
        event = stream_json(raw)
        if isinstance(event.get('usage'), dict):
            usage = event['usage']
        for choice in event.get('choices', []):
            if choice.get('index', 0) != 0:
                raise ModelStreamError('Unexpected multiple streamed completions')
            delta = choice.get('delta') or {}
            if delta.get('tool_calls') or delta.get('function_call'):
                raise ModelStreamError('Unexpected tool call in JSON completion')
            content = delta.get('content')
            if content is not None:
                if not isinstance(content, str):
                    raise ModelStreamError('Streamed text must be a string')
                if on_text:
                    on_text(content)
                text.append(content)
            if choice.get('finish_reason') is not None:
                finish = choice['finish_reason']
    if (not done or finish is None or usage is None
            or any(type(usage.get(k)) is not int or usage[k] < 0 for k in ('prompt_tokens', 'completion_tokens'))):
        raise ModelStreamError('Incomplete OpenAI stream: require finish_reason, usage and [DONE]')
    return ''.join(text), usage, finish


def collect_anthropic(lines, on_text=None):
    blocks, usage, finish = {}, {}, None
    started, stopped, final_usage = False, False, False
    for raw in sse_events(lines):
        event = stream_json(raw)
        kind = event.get('type')
        if kind == 'message_start':
            if started:
                raise ModelStreamError('Duplicate streamed message_start')
            started = True
            usage.update(event.get('message', {}).get('usage') or {})
        elif kind == 'content_block_start':
            block = event.get('content_block') or {}
            if block.get('type') == 'text':
                if on_text:
                    on_text(block.get('text', ''))
                blocks[event['index']] = [block.get('text', '')]
        elif kind == 'content_block_delta':
            delta = event.get('delta') or {}
            if delta.get('type') == 'text_delta':
                if event['index'] not in blocks or not isinstance(delta.get('text'), str):
                    raise ModelStreamError('Text delta without a valid text block')
                if on_text:
                    on_text(delta['text'])
                blocks[event['index']].append(delta['text'])
        elif kind == 'message_delta':
            reason = (event.get('delta') or {}).get('stop_reason')
            if reason is not None:
                finish = reason
            current_usage = event.get('usage') or {}
            usage.update(current_usage)  # Anthropic usage deltas are cumulative.
            final_usage = final_usage or 'output_tokens' in current_usage
        elif kind == 'message_stop':
            stopped = True
            break
        # Ignore ping, thinking/signature and future non-text metadata events.
    if (not started or not stopped or finish is None or not final_usage
            or any(type(usage.get(k)) is not int or usage[k] < 0 for k in ('input_tokens', 'output_tokens'))):
        raise ModelStreamError('Incomplete Anthropic stream: require start, stop_reason, final usage and message_stop')
    text = ''.join(''.join(blocks[index]) for index in sorted(blocks))
    return text, usage, 'stop' if finish == 'end_turn' else finish


class ModelClient(OriginalClient):
    def complete_guarded(self, system, value, *, on_text, max_tokens):
        view = copy(self)
        view.env = {**self.env, 'LLM_MAX_TOKENS': str(max_tokens)}
        view._text_callback = on_text
        return view.complete(system, value)

    def __init__(self,env):
        super().__init__(env)
        proxy=env.get('LLM_HTTP_PROXY')
        if proxy:
            if urlsplit(proxy).scheme not in ('http','https'):
                raise ValueError('LLM_HTTP_PROXY must be an explicit HTTP(S) proxy URL')
            self.client.close()
            transport=httpx.Client(proxy=proxy,timeout=90,trust_env=False)
            if self.protocol=='anthropic':self.client=transport
            else:
                from openai import OpenAI
                self.client=OpenAI(api_key=env['OPENAI_API_KEY'],base_url=self.url,
                                   http_client=transport,max_retries=0)
        parsed=urlsplit(self.url)
        self.is_opencode_go=parsed.hostname=='opencode.ai' and parsed.path.rstrip('/').startswith(('/inference/go','/zen/go'))
        self.go_headers={}
        if self.is_opencode_go:
            timeout=httpx.Timeout(float(env.get('LLM_REQUEST_TIMEOUT_SECONDS','300')),connect=20)
            self.go_headers={'User-Agent':env.get('LLM_USER_AGENT','FiboHybridQA/1.0'),
                'x-opencode-session':env.get('OPENCODE_SESSION_ID') or str(uuid4())}
            if self.protocol=='anthropic':
                self.client.headers.update(self.go_headers)
                self.client.timeout=timeout
            else:
                # The pipeline already owns transport retries. Avoid SDK retries
                # multiplying them for long ontology-generation requests.
                self.client=self.client.with_options(timeout=timeout,max_retries=0)

    def complete(self,system,value):
        if self.protocol=='anthropic':
            endpoint=self.url+('/messages' if self.url.endswith('/v1') else '/v1/messages')
            body={'model':self.env['OPENAI_MODEL'],'system':system,
                  'messages':[{'role':'user','content':json.dumps(value,ensure_ascii=False)}],
                  'temperature':0,'max_tokens':int(self.env.get('LLM_MAX_TOKENS','10000')),'stream':True}
            if 'deepseek' in self.env['OPENAI_MODEL'].casefold() or self.env.get('LLM_THINKING'):
                body['thinking']={'type':self.env.get('LLM_THINKING','disabled')}
            with self.client.stream('POST',endpoint,
                    headers={'x-api-key':self.env['OPENAI_API_KEY'],'anthropic-version':'2023-06-01'},json=body) as response:
                response.raise_for_status()
                return collect_anthropic(response.iter_lines(), getattr(self, '_text_callback', None))
        options={}
        if self.is_opencode_go:
            options['extra_headers']=self.go_headers
            if self.env.get('LLM_THINKING'):
                options['extra_body']={'thinking':{'type':self.env['LLM_THINKING']}}
        with self.client.chat.completions.with_streaming_response.create(model=self.env['OPENAI_MODEL'],
                messages=[{'role':'system','content':system},{'role':'user','content':json.dumps(value,ensure_ascii=False)}],
                temperature=0,max_tokens=int(self.env.get('LLM_MAX_TOKENS','6000')),
                response_format={'type':'json_object'},stream=True,stream_options={'include_usage':True},**options) as response:
            return collect_openai(response.iter_lines(), getattr(self, '_text_callback', None))
