import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_deterministic_decomposition_pilot_v1 as pilot


def test_four_decomposition_cases_have_distinct_boundaries_and_probes():
    assert set(pilot.CASES)=={3,4,6,14,15,19,23,24}
    assert len({case['boundary'] for case in pilot.CASES.values()})>=5
    assert all(case['probe'] for case in pilot.CASES.values())


def test_answer_equivalence_compares_values_not_wrapping_kind():
    assert pilot.answer_equivalent({'kind':'text','value':'A'},{'kind':'list','value':'A'})
    assert pilot.answer_equivalent(None,None)
    assert not pilot.answer_equivalent(None,{'kind':'list','value':['A']})
