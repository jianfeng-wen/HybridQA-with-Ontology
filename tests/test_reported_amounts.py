import json

from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.query_planner import answer_question


def data():
    return {"context_id":"fixture","dimensions":[
        {"id":"m","label":"Cost","kind":"metric"},{"id":"u","label":"Dollar symbol","kind":"unit","unit_kind":"money"}
    ],"observations":[{"id":"o","cell_id":"r1c1","source_id":"cell","raw_value":"$42","reported_number":"42",
                       "normalization_factor":None,"normalized_value":None,"normalization_status":"reported_only",
                       "bindings":{"metric":["m"],"unit":["u"]},"text_links":[],"evidence":[]}]}


def test_reported_reference_is_available_without_normalized_arithmetic():
    selectors = [{"metric":"Cost"}]
    graph = data()
    report = execute(graph,{"operation":"lookup","selectors":selectors,"value_mode":"reported"})
    assert report["answer"]["value"] == "42"
    assert report["answer"]["normalization_status"] == "reported_only"
    assert execute(graph,{"operation":"lookup","selectors":selectors})["failure"]["code"] == "normalization_scale_unknown"
    assert execute(graph,{"operation":"sum","selectors":selectors*2,"value_mode":"reported"})["failure"]["code"] == "invalid_operation_arguments"


def test_planner_cannot_silently_choose_reported_figures():
    class Client:
        def complete(self, prompt, packet):
            return json.dumps({"status":"planned","reason":"number","query":{
                "operation":"lookup","value_mode":"reported","selectors":[{"metric":"Cost"}]
            }}), None, "stop"

    blocked = answer_question(data(),"What was the cost?",Client())
    assert blocked["failure"]["code"] == "normalization_scale_unknown"
    assert blocked["value_mode_adjustment"]["executed"] == "normalized"
    assert answer_question(data(),"What was the cost as printed?",Client())["execution"]["answer"]["value"] == "42"

