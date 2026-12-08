import json
from fibo_hybridqa.query_planner import answer_question


def test_planner_payload_and_unrecognized_label():
    graph = {
        "context_id":"example",
        "dimensions":[{"id":"metric","kind":"metric","label":"Sales"}],
        "observations":[{"id":"observation","bindings":{"metric":["metric"]},"normalized_value":"918273",
                         "raw_value":"918,273","text_links":[]}]
    }

    class Client:
        def complete(self, prompt, payload):
            assert "918273" not in json.dumps(payload)
            assert "918,273" not in json.dumps(payload)
            return json.dumps({"status":"planned","reason":"lookup","query":{
                "operation":"lookup","selectors":[{"metric":"Invented"}]
            }}), None, "stop"

    outcome = answer_question(graph, "What were sales?", Client())
    assert outcome["execution"] is None
    assert outcome["failure"]["code"] == "invalid_plan"

