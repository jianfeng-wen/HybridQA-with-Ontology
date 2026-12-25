import json
from types import SimpleNamespace

import httpx
import pytest
from openai import OpenAI
from pydantic import BaseModel

from fibo_hybridqa.model_client_v4 import (
    ModelClient, ModelStreamError, collect_anthropic, collect_openai,
)
from fibo_hybridqa import sequential_schema_v4 as s


def frames(events, terminal=False):
    text = ': keep-alive\n\n' + ''.join('data: ' + json.dumps(e, ensure_ascii=False) + '\n\n' for e in events)
    if terminal:
        text += 'data: [DONE]\n\n'
    return text


def oa_events(reason='stop'):
    return [
        {'choices': [{'index': 0, 'delta': {'reasoning_content': 'not JSON'}}]},
        {'choices': [{'index': 0, 'delta': {'content': '{"city":"'}}]},
        {'choices': [{'index': 0, 'delta': {'content': '北京"}'}, 'finish_reason': reason}]},
        {'choices': [], 'usage': {'prompt_tokens': 13, 'completion_tokens': 7, 'total_tokens': 20,
                                 'prompt_tokens_details': {'cached_tokens': 8}}},
    ]


def an_events(reason='end_turn'):
    return [
        {'type': 'message_start', 'message': {'usage': {'input_tokens': 12, 'output_tokens': 0,
                                                       'cache_read_input_tokens': 30}}},
        {'type': 'ping'},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking'}},
        {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'ignored'}},
        {'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'text', 'text': '{'}},
        {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': '"ok":true}'}},
        {'type': 'message_delta', 'delta': {}, 'usage': {'output_tokens': 3}},
        {'type': 'message_delta', 'delta': {'stop_reason': reason}, 'usage': {'output_tokens': 7}},
        {'type': 'message_stop'},
    ]


def test_guarded_completion_closes_stream_without_changing_main_budget():
    from fibo_hybridqa.segmented_graph_v6 import RepetitionError, StreamGuard
    from fibo_hybridqa.temporal_foundation_v6 import POSITION
    nodes = [{'id': 'e'+str(i), 'class_id': POSITION, 'label': '2001',
              'evidence': [{'source_id': 'p', 'quote': '2001'}]} for i in range(5)]
    content = json.dumps({'entities': nodes})
    data = frames([{'choices': [{'index': 0, 'delta': {'content': content}}]}], True).encode()
    c = ModelClient({'OPENAI_API_KEY': 'test', 'OPENAI_MODEL': 'test',
                     'OPENAI_BASE_URL': 'https://test.invalid/v1', 'LLM_MAX_TOKENS': '1000'})
    c.client.close()
    stream = ByteChunks(data)
    seen = []

    def response(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=stream)

    c.client = OpenAI(api_key='test', base_url=c.url, max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(response)))
    try:
        with pytest.raises(RepetitionError):
            c.complete_guarded('Build', {}, on_text=StreamGuard().feed, max_tokens=128)
        assert stream.closed and seen[0]['max_tokens'] == 128
        assert c.env['LLM_MAX_TOKENS'] == '1000'
    finally:
        c.close()


class ByteChunks(httpx.SyncByteStream):
    def __init__(self, data, fail=False):
        self.data, self.fail, self.closed = data, fail, False

    def __iter__(self):
        # Deliberately split UTF-8 codepoints and SSE frame separators.
        for b in self.data:
            yield bytes([b])
        if self.fail:
            raise httpx.ReadError('socket closed in the middle of a frame')

    def close(self):
        self.closed = True


def test_openai_real_client_assembles_byte_split_sse_and_preserves_usage():
    c = ModelClient({'OPENAI_API_KEY': 'test', 'OPENAI_MODEL': 'test', 'OPENAI_BASE_URL': 'https://test.invalid/v1'})
    c.client.close()
    stream = ByteChunks(frames(oa_events(), True).encode())
    c.client = OpenAI(api_key='test', base_url=c.url, max_retries=0,
                      http_client=httpx.Client(transport=httpx.MockTransport(
                          lambda _: httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=stream))))
    try:
        text, usage, finish = c.complete('prompt', {})
        assert json.loads(text) == {'city': '北京'}
        assert usage['total_tokens'] == 20 and usage['prompt_tokens_details']['cached_tokens'] == 8
        assert finish == 'stop' and stream.closed
    finally:
        c.close()


@pytest.mark.parametrize('events,done', [(oa_events(), False), (oa_events()[:-1], True),
                                         ([{'choices': [{'delta': {'content': '{}'}}]}, oa_events()[-1]], True)])
def test_openai_rejects_missing_terminal_finish_or_usage(events, done):
    with pytest.raises(ModelStreamError, match='Incomplete OpenAI'):
        collect_openai(iter(frames(events, done).splitlines()))


def test_http_200_error_event_is_not_a_successful_completion():
    with pytest.raises(ModelStreamError, match='error event'):
        collect_openai(iter(frames([{'error': {'message': 'overloaded'}}], True).splitlines()))


def test_empty_usage_is_not_accepted_as_accounted_completion():
    events = oa_events()
    events[-1]['usage'] = {}
    with pytest.raises(ModelStreamError, match='Incomplete OpenAI'):
        collect_openai(iter(frames(events, True).splitlines()))


def test_unterminated_sse_frame_is_rejected():
    with pytest.raises(ModelStreamError, match='inside an SSE frame'):
        collect_openai(iter(['data: {"choices":[]}']))


def test_socket_failure_never_returns_partial_json_and_response_is_closed():
    c = ModelClient({'OPENAI_API_KEY': 'test', 'OPENAI_MODEL': 'test', 'OPENAI_BASE_URL': 'https://test.invalid/v1'})
    c.client.close()
    stream = ByteChunks(frames(oa_events()[:2]).encode(), fail=True)
    c.client = OpenAI(api_key='test', base_url=c.url, max_retries=0,
                      http_client=httpx.Client(transport=httpx.MockTransport(
                          lambda _: httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=stream))))
    try:
        with pytest.raises(httpx.ReadError):
            c.complete('prompt', {})
        assert stream.closed
    finally:
        c.close()


def test_anthropic_text_blocks_and_cumulative_usage():
    text, usage, finish = collect_anthropic(iter(frames(an_events()).splitlines()))
    assert json.loads(text) == {'ok': True}
    assert usage == {'input_tokens': 12, 'output_tokens': 7, 'cache_read_input_tokens': 30}
    assert finish == 'stop'


@pytest.mark.parametrize('events', [an_events()[:-1], an_events()[1:],
                                   [e for e in an_events() if e['type'] != 'message_delta']])
def test_anthropic_incomplete_stream_is_rejected(events):
    with pytest.raises(ModelStreamError, match='Incomplete Anthropic'):
        collect_anthropic(iter(frames(events).splitlines()))


@pytest.mark.parametrize('protocol', ['openai', 'anthropic'])
def test_complete_truncated_stream_still_hits_existing_unscored_guard(tmp_path, protocol):
    class Payload(BaseModel):
        ok: bool
    def complete(*_):
        if protocol == 'openai':
            return collect_openai(iter(frames(oa_events('length'), True).splitlines()))
        return collect_anthropic(iter(frames(an_events('max_tokens')).splitlines()))
    client = SimpleNamespace(env={'OPENAI_MODEL': 'test', 'LLM_MAX_TOKENS': '65536'},
                             protocol=protocol, complete=complete)
    with pytest.raises(s.ModelOutputTruncatedError):
        s.invoke(client, 'prompt', {}, Payload, lambda v: v, tmp_path)
    assert not list(tmp_path.glob('[0-9a-f]' * 64 + '.json'))
    failure = json.loads(next(tmp_path.glob('failed-*.json')).read_text())
    assert failure['status'] == 'output_truncated_unscored'


def test_incomplete_stream_uses_existing_bounded_transport_retries(tmp_path, monkeypatch):
    class Payload(BaseModel):
        ok: bool
    calls = []
    def fail(*_):
        calls.append(1)
        raise ModelStreamError('missing DONE')
    client = SimpleNamespace(env={'OPENAI_MODEL': 'test'}, protocol='openai', complete=fail)
    monkeypatch.setattr(s.time, 'sleep', lambda _: None)
    with pytest.raises(RuntimeError, match='transport failed after three attempts'):
        s.invoke(client, 'prompt', {}, Payload, lambda v: v, tmp_path)
    assert len(calls) == 3
    assert len(list(tmp_path.glob('failed-*.json'))) == 1
