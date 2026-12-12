"""ReAct over validated F: helper calls, observed-result bindings, grounded finish."""
from copy import deepcopy
from decimal import Decimal,InvalidOperation
from pathlib import Path
import re
from typing import Literal
from pydantic import Field
from . import sequential_schema_v4 as s
from .function_calls_v6 import extract_arguments
from .schema_function_agent_v5 import schema_view,function_spec
from .operator_contracts import ContractError
from .oak_runtime_v6 import run_function
from .function_semantic_audit_v6 import empty_result_diagnostic
from .function_failure_diagnosis_v6 import diagnose_failure


class Action(s.Strict):
    action:Literal['call_function','finish','abstain']
    function_id:str|None=None
    arguments:dict=Field(default_factory=dict)
    result_id:str|None=None
    support_result_ids:list[str]=Field(default_factory=list)
    answer:s.Answer|None=None
    reason:str|None=None


def bind_arguments(client,question,function,schema,graph,cache,bindings,results):
    specs={p['name']:p for p in function['parameters']}
    if set(bindings)-set(specs):raise ContractError('ARGUMENT','Unknown function parameter')
    args={};sources=[];suggestions={}
    for name,ref in bindings.items():
        if not isinstance(ref,dict) or '$result' not in ref:
            if not specs[name].get('slot'):
                raise ContractError('ARGUMENT_SOURCE','Non-query helper inputs require an observed $result reference')
            suggestions[name]=deepcopy(ref)
            continue
        if set(ref)-{'$result','path'}:
            raise ContractError('ARGUMENT_SOURCE','Unknown prior-result binding fields')
        rid=ref['$result']
        if rid not in results:raise ContractError('RESULT_REFERENCE','Unknown prior result '+str(rid))
        path=ref.get('path',[]);value=results[rid]['value']
        if not isinstance(path,list):raise ContractError('RESULT_PATH','path must be a list relative to result.value')
        for key in path:
            if isinstance(value,list):
                if type(key) is not int or not 0<=key<len(value):raise ContractError('RESULT_PATH','List path requires an in-range integer')
            elif isinstance(value,dict):
                if not isinstance(key,str) or key not in value:raise ContractError('RESULT_PATH','Unknown object field')
            else:raise ContractError('RESULT_PATH','Cannot descend into scalar')
            value=value[key]
        if not results[rid]['fact_ids']:raise ContractError('NO_EVIDENCE','Prior result has no source provenance')
        p=specs[name]
        if p['kind'] in ('entity','entity_ids'):
            values=value if p['kind']=='entity_ids' else [value]
            entities={e['id']:e for e in graph['entities']}
            target=p.get('class_id') or (p.get('resolver') or {}).get('class_id')
            if not isinstance(values,list) or any(not isinstance(v,str) or v not in entities for v in values):
                raise ContractError('ARGUMENT_TYPE','Expected actual graph entity IDs')
            if target and any(not s.subclass(entities[v]['class_id'],target,schema) for v in values):
                raise ContractError('ARGUMENT_TYPE','Observed entity has incompatible Schema type')
        elif p['kind']=='entity_records':
            if not isinstance(value,list):raise ContractError('ARGUMENT_TYPE','entity_records requires a prior-result list')
            entities={e['id']:e for e in graph['entities']}
            target=p.get('class_id')
            for record in value:
                if not isinstance(record,dict) or not {'id','type','properties'}<=record.keys():
                    raise ContractError('ARGUMENT_TYPE','entity_records requires id, type and properties')
                if record['id'] not in entities or record['type']!=entities[record['id']]['class_id']:
                    raise ContractError('ARGUMENT_TYPE','entity_records disagrees with current graph identity')
                if target and not s.subclass(entities[record['id']]['class_id'],target,schema):
                    raise ContractError('ARGUMENT_TYPE','entity_records has incompatible Schema type')
        args[name]=deepcopy(value);sources.append({'parameter':name,'source_result_id':rid,'path':path})
    rest=deepcopy(function);rest['parameters']=[p for p in function['parameters'] if p['name'] not in args]
    extracted,slots=extract_arguments(client,question,rest,schema,graph,cache)
    for name,value in suggestions.items():
        raw_slot=slots.get('slots',{}).get(name,{}).get('value')
        if name not in extracted or (value!=extracted[name] and value!=raw_slot):
            raise ContractError('ARGUMENT_SOURCE','Suggested query argument disagrees with evidence-validated extraction: '+name)
    args.update(extracted)
    return args,{'arguments':args,'query_extraction':slots,'result_bindings':sources,
                 'verified_query_suggestions':suggestions}


def leaves(value):
    if isinstance(value,dict):return [x for v in value.values() for x in leaves(v)]
    if isinstance(value,list):return [x for v in value for x in leaves(v)]
    return [value]


def grounded_answer(answer,observations):
    candidates=[v for r in observations for v in leaves(r['value']) if v is not None]
    def supported(value):
        if answer['kind']=='numeric':
            try:
                number=Decimal(str(value))
                return number.is_finite() and any(str(v)==str(value) or _numeric_equal(v,number) for v in candidates)
            except InvalidOperation:return False
        return any(str(value)==str(v) or (isinstance(value,str) and value.strip() and isinstance(v,str) and value in v) for v in candidates)
    values=answer['value'] if isinstance(answer['value'],list) else [answer['value']]
    if not values or not all(supported(v) for v in values):
        raise ContractError('ANSWER_EVIDENCE','Final answer must select observed values/spans; use F for computations')
    return answer


def _numeric_equal(value,number):
    try:return Decimal(str(value)).is_finite() and Decimal(str(value))==number
    except InvalidOperation:return False


EXCLUSIVE_CUES=re.compile(r'\b(only|sole|unique|exactly one)\b',re.I)


def exclusive_multi_value_policy(question,answer,observations):
    if not EXCLUSIVE_CUES.search(question):return {'applied':False}
    candidates=[]
    for value in leaves([row['value'] for row in observations]):
        if value is None:continue
        normalized=str(value)
        if normalized not in candidates:candidates.append(normalized)
    if len(candidates)<=1:return {'applied':True,'candidate_count':len(candidates),
        'status':'unique'}
    selected=answer.get('value')
    values=selected if isinstance(selected,list) else [selected]
    normalized={str(value) for value in values}
    complete=normalized==set(candidates)
    if answer.get('kind')!='list' or not complete:
        raise ContractError('AMBIGUOUS_MULTIPLE_VALUES',
            'Exclusive wording conflicts with multiple observed values; do not select one. '
            'Return the complete observed list or abstain with the ambiguity evidence.')
    return {'applied':True,'candidate_count':len(candidates),
        'status':'all_values_surfaced'}


def run_agent(client,prompt,question,schema,graph,cache,max_turns=20,functions=None):
    library={f['id']:f for f in functions or []};events=[];results={};attempts={}
    successful_calls={}
    frozen_schema=s.digest(schema);frozen_functions=s.digest(functions or [])
    rejected_actions=0
    for turn in range(max_turns):
        payload={'question':question,'schema':schema_view(schema),'schema_sha256':frozen_schema,
            'function_library_sha256':frozen_functions,'functions':[function_spec(f) for f in library.values()],
            'results':results,'recent_steps':events[-5:],'remaining_turns':max_turns-turn}
        try:response,key=s.invoke(client,prompt,payload,Action,lambda v:v,Path(cache)/'agent')
        except ValueError as exc:
            return {'events':events,'answer':None,'abstained':True,'support':[],'reason':'agent_protocol_error','error':str(exc)}
        action=Action.model_validate(response)
        event={'turn':turn+1,'action':response,'request_key':key,'schema_sha256':frozen_schema,
               'function_library_sha256':frozen_functions};events.append(event)
        fn=None;binding=None
        try:
            if action.action=='call_function':
                if action.function_id not in library:raise ContractError('FUNCTION_UNAVAILABLE',str(action.function_id))
                fn=library[action.function_id]
                args,binding=bind_arguments(client,question,fn,schema,graph,cache,action.arguments,results)
                signature=s.digest([fn['id'],args]);attempts[signature]=attempts.get(signature,0)+1
                if signature in successful_calls:
                    raise ContractError('REUSE_EXISTING_RESULT',
                        'This function and argument set already succeeded as '+
                        successful_calls[signature]+'; bind that result instead of querying again')
                if attempts[signature]>2:raise ContractError('NO_PROGRESS','Repeated identical function and arguments; choose another action')
                result=run_function(fn,args,schema,graph)
                prior={b['source_result_id'] for b in binding['result_bindings']}
                result['fact_ids']=sorted(set(result['fact_ids'])|{fid for rid in prior for fid in results[rid]['fact_ids']})
                rid='result'+str(turn+1);results[rid]=result
                successful_calls[signature]=rid
                event['observation']={'result_id':rid,**result,'parameter_extraction':binding}
                rejected_actions=0
                if result['value']==[]:
                    event['observation']['empty_result_diagnostic']=empty_result_diagnostic(fn,result['trace'],args)
            elif action.action=='finish':
                ids=list(dict.fromkeys(([action.result_id] if action.result_id else [])+action.support_result_ids))
                if not ids or any(rid not in results for rid in ids):raise ContractError('RESULT_REFERENCE','Finish needs observed result IDs')
                observations=[results[rid] for rid in ids]
                if all(r['value']==[] for r in observations):
                    raise ContractError('EMPTY_RESULT','Empty tool output is a valid observation, not a grounded task answer; inspect filters or abstain')
                support=sorted({fid for r in observations for fid in r['fact_ids']})
                if not support:raise ContractError('NO_EVIDENCE','Finish has no grounded source evidence')
                ambiguity={'applied':False}
                if action.answer is not None:
                    answer=grounded_answer(action.answer.model_dump(),observations)
                    ambiguity=exclusive_multi_value_policy(
                        question,answer,observations)
                elif len(ids)==1:
                    if observations[0]['kind']=='records':
                        raise ContractError('HELPER_ONLY','Entity records must be passed to another function; select a scalar answer first')
                    answer=s.Answer.model_validate({'kind':observations[0]['kind'],'value':observations[0]['value']}).model_dump()
                    ambiguity=exclusive_multi_value_policy(
                        question,answer,observations)
                else:raise ContractError('ANSWER','Specify an observed answer when finishing from multiple results')
                return {'events':events,'answer':answer,'abstained':False,'support':support,
                    'support_result_ids':ids,'answer_functions':sorted({r['function_id'] for r in observations}),
                    'ambiguity_policy':ambiguity}
            else:return {'events':events,'answer':None,'abstained':True,'support':[],'reason':action.reason or 'insufficient_evidence'}
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            rejected_actions+=1
            event['observation']={'error':str(exc)[:1800],'error_type':getattr(exc,'code',type(exc).__name__),
                                  'function_trace':getattr(exc,'partial_trace',[])}
            if fn is not None:
                event['observation']['failure_diagnosis']=diagnose_failure(fn,exc)
            if binding is not None:
                event['observation']['parameter_extraction']=binding
                event['observation']['empty_result_diagnostic']=empty_result_diagnostic(
                    fn,getattr(exc,'partial_trace',[]),binding['arguments'])
            if rejected_actions>=3:
                return {'events':events,'answer':None,'abstained':True,'support':[],
                        'reason':'rejected_action_budget','remaining_kernel_gap':str(exc)[:1000]}
        finally:
            if s.digest(schema)!=frozen_schema or s.digest(functions or [])!=frozen_functions:raise RuntimeError('Frozen kernel mutation')
    return {'events':events,'answer':None,'abstained':True,'support':[],'reason':'function_turn_budget'}
