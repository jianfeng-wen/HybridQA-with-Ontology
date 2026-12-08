import json

from fibo_hybridqa.candidate.react_agent import run_react


class ScriptedModel:
    def __init__(self, actions):
        self.actions = iter(actions)
        self.packets = []

    def complete(self, prompt, packet):
        self.packets.append(json.loads(json.dumps(packet)))
        return json.dumps(next(self.actions)), {}, "stop"


def graph_fixture():
    text = [["", "2018", "2019"], ["Net income", "9", "12"]]
    source = {"context_id": "report", "table": {"cells": [
        {"id": f"r{r}c{c}", "row": r, "column": c, "raw_text": value}
        for r, row in enumerate(text) for c, value in enumerate(row)
    ]}, "paragraphs": []}
    specs = [("p18", "period", "2018", "r0c1"), ("p19", "period", "2019", "r0c2"),
             ("m", "metric", "Net income", "r1c0"), ("u", "unit", "unit", "")]
    dimensions = [{"id": dim, "kind": kind, "label": label, "unit_kind": "money" if dim == "u" else None,
                   "evidence": [{"source": key, "quote": label}] if key else []}
                  for dim, kind, label, key in specs]
    observations = [{"id": f"o{i}", "cell_id": cell, "source_id": cell, "raw_value": value,
                     "normalized_value": value, "normalization_factor": "1", "text_links": [],
                     "bindings": {"metric": ["m"], "period": [p], "unit": ["u"]},
                     "evidence": [{"source_id": cell, "quote": value}]}
                    for i, (cell, value, p) in enumerate([("r1c1", "9", "p18"), ("r1c2", "12", "p19")])]
    return {"context_id": "report", "dimensions": dimensions, "observations": observations}, source


def test_react_retrieves_missing_operands_after_a_tool_failure():
    graph, source = graph_fixture()
    period = {"action": "period", "plan": {"selector": {"metric": "Net income"}, "comparison": "max"}}
    client = ScriptedModel([period, {"action": "retrieve", "selector": {"metric": "Net income"}}, period,
                            {"action": "finish", "result_id": "result_3"}])
    result = run_react(graph, source, "Which year had the highest net income?", client, initial_limit=1)
    assert client.packets[1]["observations"][-1]["failure"]["code"] == "incomplete_comparison_series"
    assert client.packets[2]["observations"][-1]["added_cells"] == ["r1c2"]
    assert client.packets[3]["answer_ready_results"][0]["result_id"] == "result_3"
    assert result["execution"]["answer"]["value"] == "2019"
    assert result["execution"]["citations"][0]["location"] == "r0c2"
    assert result["tool_calls"] == 3


def test_react_rejects_invented_answers_and_enforces_one_call():
    graph, source = graph_fixture()
    retrieve = {"action": "retrieve", "selector": {"metric": "Net income"}}
    client = ScriptedModel([retrieve, {"action": "finish", "result_id": "result_1"}, retrieve])
    result = run_react(graph, source, "What was net income in 2019?", client, max_tool_calls=1)
    assert result["execution"] is None
    assert result["events"][1]["observation"]["error"] == "result_not_answer_ready"
    assert result["events"][2]["observation"]["error"] == "tool_budget_exhausted"
    assert result["tool_calls"] == 1


def test_required_recovery_blocks_same_incomplete_action_until_cells_added():
    graph, source = graph_fixture()
    period = {"action": "period", "plan": {"selector": {"metric": "Net income"}, "comparison": "max"}}
    recover = {"action": "retrieve_cells", "cells": ["r1c2"]}
    client = ScriptedModel([period, period, recover, period, {"action": "finish", "result_id": "result_4"}])
    result = run_react(graph, source, "Which year had the highest net income?", client,
                       initial_limit=1, enable_threshold_recovery=True)
    assert client.packets[1]["required_recovery"]["suggested_action"] == recover
    assert client.packets[1]["required_recovery"]["missing_periods"] == ["2019"]
    assert result["events"][1]["observation"]["error"] == "retrieval_required"
    assert client.packets[3]["required_recovery"] is None
    assert result["execution"]["answer"]["value"] == "2019"
    assert result["tool_calls"] == 3
