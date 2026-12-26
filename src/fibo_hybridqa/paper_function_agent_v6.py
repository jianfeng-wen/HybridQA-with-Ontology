"""ReAct over validated F: helper calls, observed-result bindings, grounded finish."""
import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from functools import reduce
from operator import or_
from pathlib import Path
from typing import Literal

from pydantic import (
    Field,
    RootModel,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    create_model,
    model_serializer,
)

from . import sequential_schema_v4 as s
from .function_calls_v6 import extract_arguments
from .function_failure_diagnosis_v6 import diagnose_failure
from .function_semantic_audit_v6 import empty_result_diagnostic
from .oak_runtime_v6 import run_function
from .operator_contracts import ContractError
from .schema_arguments_v6 import validate_value as validate_schema_argument
from .schema_function_agent_v5 import function_spec, schema_view


class Action(s.Strict):
    action:Literal['call_function','finish','abstain']
    function_id:str|None=None
    arguments:dict=Field(default_factory=dict)
    result_id:str|None=None
    support_result_ids:list[str]=Field(default_factory=list)
    answer:s.Answer|None=None
    reason:str|None=None


class ResultBinding(s.Strict):
    result_id: StrictStr = Field(alias='$result')
    path: list[StrictInt | StrictStr] = Field(default_factory=list)

    @model_serializer
    def wire_value(self):
        return {'$result': self.result_id, 'path': self.path}


class CallBindings(s.Strict):
    @model_serializer(mode='wrap')
    def supplied_fields(self, handler):
        # Omitted query/Schema inputs must remain omitted for executor binding.
        return {k: v for k, v in handler(self).items() if k in self.model_fields_set}


def catalog_action_model(functions, schema, base=Action):
    """Expose a function-specific argument schema, then validate it locally too."""
    variants = []
    schema_ids = [e['id'] for elements in schema.values() for e in elements]
    for fn in functions:
        fields = {}
        for p in fn['parameters']:
            annotation = ResultBinding
            optional = not p.get('required', True)
            if p['kind'] == 'schema_element':
                candidates = (p.get('slot') or {}).get('enum')
                ids = [v for v in schema_ids if candidates is None or v in candidates]
                annotation = Literal[tuple(ids)] | ResultBinding if ids else ResultBinding
                optional = True  # Executor can bind a missing Schema input.
            elif p.get('slot'):
                literal = {'number': StrictInt | StrictFloat, 'string': StrictStr,
                           'boolean': StrictBool, 'array': list}[(p['slot'])['type']]
                # A numeric executor parameter cannot accept a raw unit string.
                if p['kind'] == 'number':
                    literal = StrictInt | StrictFloat
                annotation = literal | ResultBinding
                optional = True  # Executor extracts and resolves query slots.
            if p.get('nullable'):
                annotation = annotation | None
            fields[p['name']] = (annotation, Field(default=None if optional else ...,
                description=p['description']))
        arguments = create_model('Bindings_'+fn['id'], __base__=CallBindings, **fields)
        variants.append(create_model('Call_'+fn['id'], __base__=base,
            action=(Literal['call_function'], ...), function_id=(Literal[fn['id']], ...),
            arguments=(arguments, Field(default_factory=arguments))))
    for name in ('finish', 'abstain'):
        variants.append(create_model('Action_'+name, __base__=base, action=(Literal[name], ...),
            arguments=(CallBindings, Field(default_factory=CallBindings))))
    if base is ProgramAction:
        variants.append(create_model('Action_run_program', __base__=base, action=(Literal['run_program'], ...)))
    return create_model('CatalogAction', __base__=RootModel[reduce(or_, variants)])


def binding_contract(function):
    return {p['name']: ('schema_id_or_observed_result' if p['kind'] == 'schema_element' else
            'executor_query_slot_omit_by_default' if p.get('slot') else 'observed_result_reference')
            for p in function['parameters']}


def bind_arguments(client,question,function,schema,graph,cache,bindings,results,*,query_extractor=None):
    specs={p['name']:p for p in function['parameters']}
    if set(bindings)-set(specs):raise ContractError('ARGUMENT','Unknown function parameter')
    args={};sources=[];suggestions={};schema_bindings=[]
    for name,ref in bindings.items():
        if specs[name]['kind']=='schema_element' and not (isinstance(ref,dict) and '$result' in ref):
            schema_bindings.append(validate_schema_argument(specs[name],ref,schema,source='agent_schema'))
            args[name]=deepcopy(ref)
            continue
        if not isinstance(ref,dict) or '$result' not in ref:
            if not specs[name].get('slot'):
                raise ContractError('ARGUMENT_SOURCE','Non-query helper inputs require an observed $result reference: '+name+
                    '. If this value comes from the question, declare a typed RuntimeSlotSpec in parameter.slot; '
                    'the executor will extract query evidence and normalize units. A description alone is not a slot declaration.')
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
        if specs[name]['kind']=='schema_element':
            schema_bindings.append(validate_schema_argument(specs[name],value,schema,source='observed_result'))
        args[name]=deepcopy(value);sources.append({'parameter':name,'source_result_id':rid,'path':path})
    rest=deepcopy(function);rest['parameters']=[p for p in function['parameters'] if p['name'] not in args]
    missing = [p['name'] for p in rest['parameters'] if p.get('required', True)
               and not p.get('slot') and p['kind'] != 'schema_element']
    if missing:
        raise ContractError('ARGUMENT_SOURCE','Non-query helper inputs require an observed $result reference: '+
            ', '.join(missing)+'. Declare RuntimeSlotSpec for query-derived inputs or supply prior observed results; '
            'never guess their source from parameter names.')
    extracted,slots=(query_extractor or extract_arguments)(client,question,rest,schema,graph,cache)
    for name,value in suggestions.items():
        raw_slot=slots.get('slots',{}).get(name,{}).get('value')
        if name not in extracted or (value!=extracted[name] and value!=raw_slot):
            raise ContractError('ARGUMENT_SOURCE','Suggested query argument disagrees with evidence-validated extraction: '+name)
    args.update(extracted)
    schema_bindings.extend(slots.get('schema_bindings',[]))
    return args,{'arguments':args,'query_extraction':slots,'result_bindings':sources,
                 'schema_bindings':schema_bindings,
                 'verified_query_suggestions':suggestions}


ANSWER_METADATA={'id','type','primary_key','_primary_key','_primary_key_owner',
                 '_support_ids','_quantity_issues','_unverified_properties'}


def leaves(value):
    if isinstance(value,dict):return [x for k,v in value.items() if k not in ANSWER_METADATA for x in leaves(v)]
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


EXCLUSIVE_CUES=re.compile(r'\b(only|sole|unique|exactly one)\b',re.IGNORECASE)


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


class ProgramAction(Action):
    action:Literal['call_function','run_program','finish','abstain']
    steps:list[dict]=Field(default_factory=list,max_length=12)
    parameters:list[dict]=Field(default_factory=list,max_length=8)
    output_kind:Literal['records','list','numeric','text']='list'


def temporary_program(action,schema):
    from .function_models_v4 import FunctionStep, Parameter, template_types
    from .oak_runtime_v6 import PUBLIC
    params=[Parameter.model_validate(p).model_dump() for p in action.parameters]
    steps=[FunctionStep.model_validate(v).model_dump() for v in action.steps]
    if not steps or len({p['name'] for p in params})!=len(params):
        raise ValueError('Need steps and unique parameters')
    for p in params:
        if not p['required'] or p['default'] is not None or p['kind'] in ('fact','schema_element'):
            raise ValueError('Only required query or observed parameters')
        if not p['slot'] and p['name'] not in action.arguments:
            raise ValueError('Bind non-slot parameters to prior results')
    def ref(v):
        return isinstance(v,dict) and ('$step' in v or '$param' in v)
    def check_ids(v):
        if isinstance(v,dict):
            for k,x in v.items():
                if k in ('entity_ids','start_entity_ids','anchor_ids') and not (
                    ref(x) or isinstance(x,list) and x and all(map(ref,x))):
                    raise ValueError('IDs require references: use {"$step":...}, or a declared '
                        'parameter bound with {"$result":"resultN"} in arguments; literal IDs are never invented')
                check_ids(x)
        elif isinstance(v,list):
            for x in v:check_ids(x)
    # Convert only whole, typed entity collections. Preserve every candidate.
    wired=[]
    producers={}
    reserved={x['id'] for x in steps}|{p['name'] for p in params}
    for step in steps:
        a=step['arguments']
        if step['operator']=='traverse_relations':
            a.setdefault('include_starting_entities',False)
        targets=[(a,'start_entity_ids')] if step['operator']=='traverse_relations' else []
        if step['operator']=='filter_relation_connected':
            if not isinstance(a['conditions'],list):raise ValueError('Expected conditions list')
            targets.extend((c,'anchor_ids') for c in a['conditions'] if isinstance(c,dict))
        for obj,key in targets:
            v=obj.get(key)
            if (isinstance(v,dict) and set(v)<={'$step','path','field'}
                    and v.get('path')==['entities'] and v.get('field','id')=='id'
                    and producers.get(v.get('$step')) in PUBLIC
                    and producers[v['$step']] not in ('aggregate_values','project_properties')):
                sid='wireIds'+str(len(wired))
                while sid in reserved:sid+='x'
                reserved.add(sid)
                wired.append(FunctionStep(id=sid,operator='select_ids',
                    arguments={'items':{'$step':v['$step']}}).model_dump())
                obj[key]={'$step':sid}
        producers[step['id']]=step['operator']
        wired.append(step)
        if len(wired)>32:raise ValueError('Program too long after ID conversion')
    steps=wired
    for step in steps:
        op=step['operator']
        a=step['arguments']
        if op not in (*PUBLIC,'select_ids','column_values','select_value') or step['expression'] or step['parameter']:
            raise ValueError('Unsupported temporary operator')
        for k in ('items','entities'):
            if k in a and not ref(a[k]):raise ValueError('Rows require a reference')
        if a.get('missing_value') is not None:raise ValueError('No invented missing values')
        check_ids(a)
    kind=action.output_kind
    last=steps[-1]
    projection=None
    if last['operator']=='project_properties' and kind in ('records','list'):
        fields=last['arguments'].get('property_names')
        if not isinstance(fields,list) or not fields or not all(isinstance(f,str) for f in fields):
            raise ValueError('Projection needs a non-empty property_names list of schema properties')
        if len(fields)==1:
            # One field keeps the established scalar-list adapter.
            sid='projectedValues'
            while sid in reserved:sid+='x'
            steps.append(FunctionStep(id=sid,operator='column_values',
                arguments={'items':{'$step':last['id']},'field':fields[0]}).model_dump())
            kind='list'
        else:
            # Several fields stay row-aligned intermediate records: every projected row
            # keeps its own entity identity and provenance instead of flattening columns
            # into one answer list. A later program selects one field for a scalar list.
            kind='records'
            projection={'fields':list(fields)}
    if len(steps)>32:raise ValueError('Program too long')
    fn={'id':'temporary_'+s.digest([steps,params,action.output_kind]),'description':'Read-only query',
        'label':'Temporary query','typed_projection':True,'parameters':params,'steps':steps,'output_step':steps[-1]['id'],
        'output_kind':kind,'answer_ready':kind!='records','evidence':[],
        'projection_note':projection}
    template_types(fn,schema)
    return fn


def record_bindings(schema, functions, results):
    """Type-match real observed record lists to downstream parameters, without selecting rows."""
    offers = []
    consumers = [(f['id'], p) for f in functions for p in f.get('parameters', [])
                 if p['kind'] == 'entity_records' and p.get('class_id')]
    if not consumers:
        return offers
    for rid, result in results.items():
        rows = result['value']
        if result.get('kind') != 'records' or not result.get('fact_ids') or not isinstance(rows, list) or not rows:
            continue
        if not all(isinstance(row, dict) and {'id', 'type', 'properties'} <= row.keys() for row in rows):
            continue
        classes = {r['type'] for r in rows}
        for fid, parameter in consumers:
            if all(s.subclass(cls, parameter['class_id'], schema) for cls in classes):
                offers.append({'function_id': fid, 'arguments': {parameter['name']: {'$result': rid}}})
    return offers


def binding_hints(arguments, results):
    """Suggest a pointer only for unambiguous, supported scalar observations."""
    suggestions = {}
    for name, literal in arguments.items():
        if not isinstance(literal, str) or not literal.strip():
            continue
        matches = []
        for rid, result in results.items():
            if not result.get('fact_ids'):
                continue
            value = result['value']
            if value == literal:
                matches.append({'$result': rid, 'path': []})
            elif isinstance(value, list):
                matches.extend({'$result': rid, 'path': [i]}
                               for i, item in enumerate(value) if item == literal)
        if len(matches) == 1:
            suggestions[name] = matches[0]
    return suggestions


def run_agent(client,prompt,question,schema,graph,cache,max_turns=20,functions=None,*,mode='frozen',
              neighborhood=False,suggest_bindings=False):
    if mode not in ('frozen','operators','hybrid'):raise ValueError('Unknown inference mode')
    if mode=='operators':functions=[]
    model=Action
    if mode!='frozen':
        from .operator_contracts import catalog
        model=ProgramAction
        prompt=prompt.replace('ONLY through F','through F or run_program').replace(
            'If F cannot supply','If neither F nor run_program can supply').replace(
            'if no callable producer exists','if no function or program can produce it')
        prompt+='\n'+(Path(__file__).resolve().parents[2]/'prompts/frozen_program_v6.md').read_text(encoding='utf-8')

    action_base = model
    model = catalog_action_model(functions or [], schema, action_base)
    hints=None
    if neighborhood:
        from .graph_policy_v6 import enrich
        from .neighborhood_v6 import Neighborhood
        hints=Neighborhood(enrich(schema,graph))
        prompt+="""
Use local_neighborhood for planning only, never as answer evidence. Rows are [direction from observed node, predicate, adjacent class, distinct neighbor count]. Prefer present edges that match the question roles. On an empty traversal keep the successful prefix and change the first failed hop, not later steps. Incoming reaches the relation subject. Inspect the reached class in Schema for the next outgoing role. Do not repeat failed_traversals with identical starts, direction and predicates. Truncated summaries are partial. Never infer a unique answer from counts."""
    library={f['id']:f for f in functions or []};events=[];results={};attempts={}
    successful_calls={}
    frozen_schema=s.digest(schema);frozen_functions=s.digest(functions or [])
    rejected_actions=0
    for turn in range(max_turns):
        payload={'question':question,'schema':schema_view(schema),'schema_sha256':frozen_schema,
            'function_library_sha256':frozen_functions,'functions':[
                {**function_spec(f), 'argument_binding': binding_contract(f)} for f in library.values()],
            'results':results,'recent_steps':events[-5:],'remaining_turns':max_turns-turn}
        if mode!='frozen':payload.update(mode=mode,operators=catalog())
        offers = record_bindings(schema, library.values(), results)
        if offers:
            payload['type_compatible_bindings_for_planning_only'] = offers[:24]
        if hints and hints.current:
            payload['local_neighborhood']=dict(hints.current,failed_traversals=hints.failed[-8:])
        try:response,key=s.invoke(client,prompt,payload,model,lambda v:v,Path(cache)/'agent')
        except ValueError as exc:
            return {'events':events,'answer':None,'abstained':True,'support':[],'reason':'agent_protocol_error','error':str(exc)}
        action=action_base.model_validate(response)
        event={'turn':turn+1,'action':response,'request_key':key,'schema_sha256':frozen_schema,
               'function_library_sha256':frozen_functions};events.append(event)
        fn=None;binding=None
        try:
            if action.action in ('call_function','run_program'):
                if action.action=='run_program':
                    fn=temporary_program(action,schema)
                else:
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
            if suggest_bindings and getattr(exc, 'code', None) == 'ARGUMENT_SOURCE':
                suggestions = binding_hints(action.arguments, results)
                if suggestions:
                    event['observation']['suggested_result_bindings'] = suggestions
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
            if hints and fn and binding:
                obs=event.get('observation',{})
                trace=obs.get('trace') or obs.get('function_trace')
                if trace:
                    hints.observe(fn,binding['arguments'],trace)
            if s.digest(schema)!=frozen_schema or s.digest(functions or [])!=frozen_functions:raise RuntimeError('Frozen kernel mutation')
    return {'events':events,'answer':None,'abstained':True,'support':[],'reason':'function_turn_budget'}
