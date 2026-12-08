import json
import httpx
from fibo_hybridqa.backend import ModelClient


def test_anthropic_transport_protocol_path_and_result():
    client=ModelClient({"OPENAI_API_KEY":"unit-test-key","OPENAI_BASE_URL":"https://gateway.invalid/anthropic","OPENAI_MODEL":"test"})
    assert client.protocol=="anthropic"
    client.client.close()
    def handle(request):
        assert request.url.path=="/anthropic/v1/messages"
        assert request.headers["x-api-key"]=="unit-test-key"
        body=json.loads(request.content)
        assert body["system"]=="system instructions"
        assert "response_format" not in body
        return httpx.Response(200,json={"content":[{"type":"text","text":"{}"}],"usage":{"input_tokens":10,"output_tokens":2},"stop_reason":"end_turn"})
    client.client=httpx.Client(transport=httpx.MockTransport(handle))
    assert client.complete("system instructions",{"source":{}})==("{}",{"input_tokens":10,"output_tokens":2},"stop")
    client.close()
