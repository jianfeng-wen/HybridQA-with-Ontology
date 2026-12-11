import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_grounding_pattern_pilot_v1 as pilot


def test_query_bound_test_is_added_once_for_slot_function():
    function={'upsert':[{'id':'f','answer_ready':True,
        'parameters':[{'name':'name','slot':{'type':'string'}}]}]}
    tests=[]
    assert len(pilot.add_query_bound_tests(function,tests))==1
    assert len(pilot.add_query_bound_tests(function,tests))==1
