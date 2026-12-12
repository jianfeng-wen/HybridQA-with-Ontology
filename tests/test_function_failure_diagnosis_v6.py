from fibo_hybridqa.function_failure_diagnosis_v6 import diagnose_failure,function_segment
from fibo_hybridqa.oak_runtime_v6 import FunctionExecutionError


def test_segment_detection_uses_contract_not_only_name():
    assert function_segment({'id':'h','output_kind':'records'})=='records_helper'
    assert function_segment({'id':'d','parameters':[{'kind':'entity_records'}]})=='downstream'
    assert function_segment({'id':'p','output_kind':'list','parameters':[]})=='pipeline'


def test_failure_diagnosis_reports_operator_error_type_and_partial_trace():
    error=FunctionExecutionError('bad filter')
    error.code='FUNCTION_STEP'
    error.partial_trace=[
        {'step_id':'clubs','operator':'lookup_entities','value':{'entities':[{'id':'c'}]}},
        {'step_id':'cities','operator':'traverse_relations','error':'bad relation'}]
    result=diagnose_failure({'id':'x_down_0','parameters':[{'kind':'entity_records'}],
        'steps':[{'id':'clubs'},{'id':'cities'}]},error)
    assert result['segment']=='downstream'
    assert result['step_id']=='cities'
    assert result['operator']=='traverse_relations'
    assert result['error_type']=='FUNCTION_STEP'
    assert result['search_space_steps']==2
