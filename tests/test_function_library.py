import pytest
from fibo_hybridqa.function_library import propose_function_repair, validate_spec


def test_missing_guard_cannot_load_or_gain_repair_without_counterexample():
    bad = {"name":"category_share_same_period","description":"Trial",
           "inputs":"member_selectors_and_whole_selector","output":"ratio_with_source_evidence",
           "steps":["lookup_members","lookup_whole","share"]}
    with pytest.raises(ValueError,match="invalid_function_steps"):
        validate_spec(bad)
    trace = {"function":bad["name"],"resolved_period_ids":[["p1"],["p1"]],"answer":{"value":"0.2"}}
    assert propose_function_repair(bad,trace)["status"] == "no_proposal"
    trace["resolved_period_ids"][1] = ["p2"]
    repair = propose_function_repair(bad,trace)
    assert repair["status"] == "proposed"
    assert validate_spec(repair["definition"]).steps[-2:] == ["check_same_period","share"]

