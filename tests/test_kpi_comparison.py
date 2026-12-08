import pytest

from fibo_hybridqa.candidate.kpi_comparison import execute_kpi_difference
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.qa_operators import Query
from fibo_hybridqa.table_interpretation import compact

QUESTION = "What was actual minus target for cash receipts in 2022?"


@pytest.fixture
def comparison():
    source, _, _ = adapt_context({"table": {"uid": "kpi", "table": [
        ["USD in thousands", "2022 actual", "2022 target", "2022 threshold"], ["Cash receipts", "80", "95", "75"],
    ]}, "paragraphs": [], "questions": []}, "dev")
    locations, _ = compact(source)
    dimensions = [{"id": key, "label": label, "unit_kind": unit_kind}
                  for key, label, unit_kind in [("cash", "Cash receipts", None), ("year", "2022", None),
                                                ("usd", "US dollars", "money"),
                                                ("scope", "Group", None), ("target", "target", None),
                                                ("actual", "actual", None), ("threshold", "threshold", None)]]
    observations = []
    for col, role, raw in ((1, "actual", "80"), (2, "target", "95"), (3, "threshold", "75")):
        key = f"r1c{col}"
        observations.append({"id": key, "cell_id": key, "source_type": "table_cell", "currency": "USD",
                             "source_id": locations[key]["source_id"], "raw_value": raw, "evidence": [],
                             "normalized_value": str(int(raw) * 1000), "normalization_factor": "1000",
                             "bindings": {"metric": ["cash"], "period": ["year"], "unit": ["usd"],
                                          "category": [role], "subject": [], "scope": ["scope"]}})
    graph = {"context_id": source["context_id"], "dimensions": dimensions, "observations": observations}
    selectors = [{"metric": "Cash receipts", "category": role} for role in ("actual", "target")]
    return graph, source, Query(operation="difference", selectors=selectors)


def test_same_period_kpi_signed_difference_and_evidence(comparison):
    graph, source, query = comparison
    result = execute_kpi_difference(graph, source, QUESTION, query)
    assert result["answer"] == {"kind": "numeric", "value": "-15000", "unit": "money", "currency": "USD"}
    assert result["steps"][-1]["roles"] == ["actual", "target"]
    assert [item["quote"] for item in result["steps"][-1]["evidence"]] == [
        "2022 actual", "2022 target", "Cash receipts", "80", "95"]
    assert query.selectors[0].category == "actual"


@pytest.mark.parametrize(("where", "cell", "new_value", "reason"), [
    ("source", "r0c2", "2021 target", "different_reporting_year"),
    ("source", "r0c2", "2022 target excluding subsidiary", "missing_actual_target_headers"),
    ("source", "r0c2", "2022 threshold", "missing_actual_target_headers"),
    ("source", "r1c2", "96", "amount_disagrees_with_source"),
    ("graph", "scope", [], "incompatible_scope"),
    ("graph", "period", [], "different_reporting_basis"),
])
def test_kpi_rejects_mismatched_reporting_basis(comparison, where, cell, new_value, reason):
    graph, source, query = comparison
    if where == "source":
        changed, = [c for c in source["table"]["cells"] if f"r{c['row']}c{c['column']}" == cell]
        changed["raw_text"] = new_value
    else:
        graph["observations"][1]["bindings"][cell] = new_value
    result = execute_kpi_difference(graph, source, QUESTION, query)
    assert result["answer"] is None
    assert (result.get("comparison") or result["failure"]).get("reason", result["failure"]["code"]) == reason


def test_kpi_respects_explicit_operand_order_and_keeps_ratio(comparison):
    graph, source, query = comparison
    result = execute_kpi_difference(graph, source, "What is target minus actual in 2022?", query)
    assert result["comparison"]["reason"] == "operand_order_disagrees_with_question"
    ratio = query.model_copy(update={"operation": "ratio"})
    result = execute_kpi_difference(graph, source, "What is actual to target expressed as a ratio?", ratio)
    assert result["answer"]["unit"] == "ratio"
    assert "comparison" not in result

