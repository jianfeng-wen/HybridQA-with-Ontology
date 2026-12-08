import json

from fibo_hybridqa.candidate.period_reasoning import answer_period_question, period_intent


class Planner:
    def complete(self, prompt, packet):
        plan = {"selector": {"metric": "Loss"}, "comparison": "magnitude_max"}
        return json.dumps(plan), {}, "stop"


def graph_and_source(values, headers=("2018", "2019")):
    dimensions = [
        {"id": "loss", "label": "Loss"},
        {"id": "unit", "label": "USD"},
        *[{"id": f"p{i}", "label": header, "evidence": [{"source": f"r0c{i}", "quote": header}]}
          for i, header in enumerate(headers)],
    ]
    observations = [
        {"id": f"o{i}", "cell_id": f"r1c{i}", "normalized_value": str(value), "currency": "USD", "text_links": [],
         "bindings": {"metric": ["loss"], "period": [f"p{i}"], "unit": ["unit"]}}
        for i, value in enumerate(values)
    ]
    source = {"table": {"cells": [{"row": 0, "column": i, "id": f"heading:{i}", "raw_text": header}
                                   for i, header in enumerate(headers)]}, "paragraphs": []}
    return {"context_id": "report", "dimensions": dimensions, "observations": observations}, source


def test_larger_loss_uses_magnitude_and_cites_winner_header():
    graph, source = graph_and_source([-10, -20])
    result = answer_period_question(graph, graph, source, "Which year had the larger loss?", Planner())
    assert result["execution"]["answer"]["value"] == "2019"
    assert result["execution"]["citations"] == [{"location": "r0c1", "quote": "2019"}]
    assert len(result["execution"]["operands"]) == 2


def test_period_comparison_abstains_for_ties_or_missing_candidates():
    graph, source = graph_and_source([-20, -20])
    question = "Which year had the larger loss?"
    assert answer_period_question(graph, graph, source, question, Planner())["failure"]["code"] == "tied_period_extremum"
    view = {**graph, "observations": graph["observations"][:1]}
    result = answer_period_question(view, graph, source, question, Planner())
    assert result["failure"]["code"] == "incomplete_comparison_series"


def test_fiscal_year_end_requires_a_shared_date_with_source_citation():
    question = "When does each fiscal year end?"
    graph, source = graph_and_source([1, 2], ("Year Ended June 30, 2018", "Year Ended June 30, 2019"))
    view = {**graph, "observations": graph["observations"][:1]}
    result = answer_period_question(view, graph, source, question, None)
    assert result["execution"]["answer"]["value"] == "June 30"
    graph, source = graph_and_source([1, 2], ("Year Ended June 30, 2018", "Year Ended June 29, 2019"))
    result = answer_period_question(graph, graph, source, question, None)
    assert result["failure"]["code"] == "no_common_fiscal_year_end"
    assert period_intent("Which years reported income above 500?") is None
