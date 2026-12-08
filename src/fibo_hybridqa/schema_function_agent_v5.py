"""Agent explicitly reasons with read-only Schema S and function library F.

Graph operations are executed within F; Schema is not used as an instance answer.
"""
from copy import deepcopy
from pathlib import Path
from . import sequential_schema_v4 as s
from .frozen_function_agent import FunctionAction,call_from_question
from .operator_contracts import ContractError


def schema_view(schema):
    return {group:[{k:deepcopy(v) for k,v in element.items() if k not in ('evidence','origin')}
                   for element in elements] for group,elements in schema.items()}


def function_spec(f):
    return {k:f[k] for k in ('id','label','description','parameters','output_kind','answer_ready','semantic_task','schema_dependencies')}


def run_agent(client,prompt,question,schema,graph,cache,max_turns=12,functions=None):
    library={f['id']:f for f in functions or []}
    events=[];results={};attempts={}
    frozen_schema=s.digest(schema);frozen_functions=s.digest(functions or [])
    for turn in range(max_turns):
        # No raw context, entity catalog, or public operator tools are exposed.
        packet={'question':question,'schema':schema_view(schema),'schema_sha256':frozen_schema,
                'function_library_sha256':frozen_functions,'functions':[function_spec(f) for f in library.values()],
                'recent_steps':events[-5:],'results':results,'remaining_turns':max_turns-turn}
        try:
            response,key=s.invoke(client,prompt,packet,FunctionAction,lambda v:v,Path(cache)/'agent')
        except ValueError as exc:
            return {'events':events,'answer':None,'abstained':True,'support':[], 'reason':'agent_protocol_error','protocol_error':str(exc)}
        a=FunctionAction.model_validate(response)
        event={'turn':turn+1,'action':response,'request_key':key,
               'schema_sha256':frozen_schema,'function_library_sha256':frozen_functions};events.append(event)
        try:
            if a.action=='call_function':
                if a.function_id not in library:raise ContractError('FUNCTION_UNAVAILABLE',str(a.function_id))
                attempts[a.function_id]=attempts.get(a.function_id,0)+1
                if attempts[a.function_id]>2:return {'events':events,'answer':None,'abstained':True,'support':[], 'reason':'repeated_function_failure'}
                result,slots=call_from_question(client,question,library[a.function_id],schema,graph,cache)
                rid='result'+str(turn+1)
                results[rid]=result
                event['observation']={'result_id':rid,**result,'parameter_extraction':slots}
            elif a.action=='finish':
                if a.result_id not in results:raise ContractError('RESULT_REFERENCE','Finish must reference an executed function result')
                result=results[a.result_id]
                if not result['answer_ready']:raise ContractError('HELPER_ONLY','Select an answer-ready function')
                if not result['fact_ids']:raise ContractError('NO_EVIDENCE','Function has no source provenance')
                answer={'kind':result['kind'],'value':deepcopy(result['value'])}
                # Copy the value inside the executor, never ask LLM to reproduce decimals.
                return {'events':events,'answer':answer,'abstained':False,'support':result['fact_ids'],
                        'answer_from_function':result['function_id'],'result_id':a.result_id}
            else:return {'events':events,'answer':None,'abstained':True,'support':[], 'reason':a.reason or 'function_coverage_insufficient'}
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            event['observation']={'error':str(exc)[:1600],'error_type':getattr(exc,'code',type(exc).__name__), 'function_trace':getattr(exc,'partial_trace',[])}
        finally:
            if s.digest(schema)!=frozen_schema or s.digest(functions or [])!=frozen_functions:
                raise RuntimeError('Frozen kernel mutation')
    return {'events':events,'answer':None,'abstained':True,'support':[],'reason':'function_turn_budget'}
