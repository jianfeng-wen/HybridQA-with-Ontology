import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_decomposition_fault_injection_v1 as faults


def test_injection_targets_supported_operators_only():
    step={'id':'p','operator':'project_properties','arguments':{'entities':[],'property_names':['name']}}
    value=faults.inject(step)
    assert value['arguments']['property_names']==['__faultProperty__']
    assert step['arguments']['property_names']==['name']
    assert faults.inject({'id':'x','operator':'select_ids','arguments':{}}) is None


def test_empty_value_recognizes_entity_and_relation_empty_containers():
    assert faults.empty_value([])
    assert faults.empty_value({'entities':[],'relations':[]})
    assert not faults.empty_value({'entities':[{'id':'e'}]})
    assert not faults.empty_value(0)
