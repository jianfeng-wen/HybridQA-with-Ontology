"""ReAct accepts source proof attached to its selected tool result."""
import json

from rdflib import Graph

from fibo_hybridqa import fibo_react_lookup as agent


class ScriptClient:
    def __init__(self, actions):
        self.actions = iter(actions)

    def complete(self, prompt, packet):
        return json.dumps(next(self.actions)), {}, "stop"


def test_finish_accepts_attached_citation_and_rejects_invented_location(monkeypatch):
    lookup = {"action": "lookup_label", "label": "EBITDA", "year": 2019}
    fake_evidence = {"action": "finish", "result_id": "result_1", "evidence_locations": ["p999"]}
    verified = {"action": "finish", "result_id": "result_1", "evidence_locations": ["r7c1"]}
    row = {"label": "EBITDA", "cell": "r7c1", "value": "494200000", "currency": None,
           "evidence": [{"location": "r7c1", "quote": "494.2"}]}
    monkeypatch.setattr(agent.typing, "query", lambda *args, **kwargs: [row])
    result = agent.run({}, {"context_id": "test"}, (Graph(), {}), None, {},
                       "What was EBITDA in 2019?", ScriptClient([lookup, fake_evidence, verified]))
    assert result["events"][1]["observation"]["code"] == "unverified_finish"
    assert result["execution"]["citations"] == row["evidence"]
