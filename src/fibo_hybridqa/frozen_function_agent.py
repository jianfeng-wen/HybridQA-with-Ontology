"""Agent sees F only. Slot extraction and graph access are inside its executor."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from typing import Literal
from pydantic import Field
from . import sequential_schema_v4 as s
from .oak_runtime_v4 import run_function,dispatch,oak
from .operator_contracts import ContractError,extract_runtime_slots


class SlotEnvelope(s.Strict):
    slots:dict


class FunctionAction(s.Strict):
    action:Literal['call_function','finish','abstain']
    function_id:str|None=None
    result_id:str|None=None
    reason:str|None=None


def extract_arguments(client,question,function,schema,graph,cache,*,dispatcher=None):
    specs={}
    for p in function['parameters']:
        slot=p.get('slot')
        if slot:
            specs[p['name']]={**{k:v for k,v in slot.items() if v is not None},'required':p['required']}
            if not p['required']:specs[p['name']]['default']=p.get('default')
    requests=[]
    class Backend:
        def ask(self,prompt,payload,stage):
            # Native OAK validates query spans/types/enums; use normal model cache
            # and a separate small output budget for extraction.
            old=client.env
            client.env={**old,'LLM_MAX_TOKENS':'2000'}
            try:
                value,key=s.invoke(client,prompt,payload,SlotEnvelope,lambda v:v,Path(cache)/'slots')
                requests.append(key)
                return value
            finally:client.env=old
    extraction=extract_runtime_slots(query=question,slot_specs=specs,backend=Backend(),
        task_context=function['description'],max_attempts=3) if specs else {'arguments':{},'slots':{}}
    args={};resolutions=[]
    for p in function['parameters']:
        name=p['name']
        if name not in extraction['arguments']:
            if p['required']:raise ContractError('SLOT_MISSING','Required query slot not declared/extracted: '+name)
            args[name]=deepcopy(p.get('default'));continue
        value=extraction['arguments'][name];resolver=p.get('resolver')
        if resolver and value is not None:
            values=value if p['kind']=='entity_ids' else [value]
            ids=[]
            for v in values:
                kwargs={'entity_types':[resolver['class_id']]}
                if resolver['match']=='name':kwargs.update(name_query=str(v),min_score=resolver['min_score'])
                elif resolver['property_id']:
                    dtype=next(x['datatype'] for x in schema['data_properties'] if x['id']==resolver['property_id'])
                    if dtype in ('integer','decimal'):v=float(Decimal(str(v)))
                    kwargs['property_filters']={resolver['property_id']:v}
                else:raise ContractError('RESOLVER_CONFIG','Exact entity resolver needs a property_id')
                result,_=(dispatcher or dispatch)('lookup_entities',kwargs,schema,graph)
                matches=result['entities']
                if len(matches)!=1:raise ContractError('ENTITY_RESOLUTION',name+' expected1 entity, found '+str(len(matches)))
                ids.append(matches[0]['id'])
            args[name]=ids if p['kind']=='entity_ids' else ids[0]
            resolutions.append({'parameter':name,'slot_value':value,'entity_ids':ids})
        else:args[name]=value
    return args,{'slots':extraction['slots'],'resolutions':resolutions,'request_keys':requests}


def call_from_question(client,question,function,schema,graph,cache):
    args,slots=extract_arguments(client,question,function,schema,graph,cache)
    result=run_function(function,args,schema,graph)
    return result,{'arguments':args,**slots}


def function_spec(f):
    return {k:f[k] for k in ('id','label','description','parameters','output_kind','answer_ready','semantic_task')}


def run_agent(client,prompt,question,schema,graph,cache,max_turns=12,functions=None):
    library={f['id']:f for f in functions or []}
    events=[];results={};attempts={}
    frozen_schema=s.digest(schema);frozen_functions=s.digest(functions or [])
    for turn in range(max_turns):
        # No raw context, entity catalog, or public operator tools are exposed.
        packet={'question':question,'functions':[function_spec(f) for f in library.values()],
                'recent_steps':events[-5:],'results':results,'remaining_turns':max_turns-turn}
        try:
            response,key=s.invoke(client,prompt,packet,FunctionAction,lambda v:v,Path(cache)/'agent')
        except ValueError as exc:
            return {'events':events,'answer':None,'abstained':True,'support':[], 'reason':'agent_protocol_error','protocol_error':str(exc)}
        a=FunctionAction.model_validate(response)
        event={'turn':turn+1,'action':response,'request_key':key};events.append(event)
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
