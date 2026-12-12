"""Structured failure localization for decomposed function pipelines."""
from copy import deepcopy

from .oak_runtime_v6 import run_function


def function_segment(function):
    function_id=function.get('id','')
    if function.get('output_kind')=='records' or '_records_' in function_id:
        return 'records_helper'
    if ('_down_' in function_id or
            any(p.get('kind')=='entity_records' for p in function.get('parameters',[]))):
        return 'downstream'
    return 'pipeline'


def diagnose_failure(function,error):
    trace=deepcopy(getattr(error,'partial_trace',[]))
    failed=next((step for step in reversed(trace) if step.get('error')),None)
    return {'status':'failed','segment':function_segment(function),
        'function_id':function.get('id'),'step_id':failed.get('step_id') if failed else None,
        'operator':failed.get('operator') if failed else None,
        'error_type':getattr(error,'code',type(error).__name__),
        'error':str(error)[:1800],'search_space_steps':len(function.get('steps',[])),
        'inspected_steps':len(trace),'trace':trace,
        'recommendation':_recommendation(function_segment(function),
            failed.get('operator') if failed else None,getattr(error,'code',type(error).__name__))}


def _recommendation(segment,operator,error_type):
    if segment=='records_helper':
        return 'Inspect the records-boundary lookup/filter and its entity class before changing downstream code.'
    if segment=='downstream':
        return 'The helper boundary was already isolated; inspect only downstream filtering/projection for this failure.'
    if error_type=='EMPTY_RESULT':
        return 'Check whether an upstream filter removed all entities before the output step.'
    if operator:
        return 'Inspect operator '+operator+' and its declared property/relation arguments.'
    return 'Inspect the first failing step in the retained partial trace.'


def run_decomposed_chain(helper,downstream,arguments,schema,graph):
    helper_names={p['name'] for p in helper['parameters']}
    helper_args={key:value for key,value in arguments.items() if key in helper_names}
    try:
        helper_result=run_function(helper,helper_args,schema,graph)
        if not helper_result['value']:
            raise ValueError('EMPTY_RESULT: records helper returned no records')
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
        return {'status':'failed','helper_result':None,'downstream_result':None,
            'diagnosis':diagnose_failure(helper,error)}
    downstream_names={p['name'] for p in downstream['parameters']}-{'input_records'}
    downstream_args={'input_records':helper_result['value'],
        **{key:value for key,value in arguments.items() if key in downstream_names}}
    try:
        downstream_result=run_function(downstream,downstream_args,schema,graph)
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
        return {'status':'failed','helper_result':helper_result,'downstream_result':None,
            'diagnosis':diagnose_failure(downstream,error)}
    return {'status':'passed','helper_result':helper_result,
        'downstream_result':downstream_result,'diagnosis':None}
