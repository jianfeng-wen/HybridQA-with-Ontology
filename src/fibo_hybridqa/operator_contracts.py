"""Validated public-OAK boundary. Original reproduction and frozen v3 stay intact."""
from copy import deepcopy
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from .oak_runtime import oak
from pathlib import Path


class ContractError(ValueError):
    def __init__(self, code, detail):
        self.code=code
        super().__init__(code+': '+detail)


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Lookup(Strict):
    entity_types:list[str]|None=None
    entity_ids:list[str]|None=None
    primary_key:dict[str,Any]|None=None
    property_filters:dict[str,Any]|None=None
    name_query:str|None=None
    text_query:str|None=None
    fuzzy:bool=True
    top_k:int|None=Field(default=None,ge=1)
    min_score:float=Field(default=0,ge=0,le=1)


class Traverse(Strict):
    start_entity_ids:list[str]
    relation_types:list[str]|None=None
    direction:Literal['outgoing','incoming','both']='outgoing'
    max_hops:int=Field(default=1,ge=1,le=20)
    include_starting_entities:bool=True


class Projection(Strict):
    entities:Any
    property_names:list[str]
    missing_value:Any=None


class CategoricalCondition(Strict):
    field:str
    values:list[Any]
    exclude:bool=False


class NumericCondition(Strict):
    field:str
    minimum:float|None=None
    maximum:float|None=None
    equals:float|None=None
    not_equals:float|None=None
    minimum_exclusive:bool=False
    maximum_exclusive:bool=False


class OverlapCondition(Strict):
    field:str
    values:list[Any]
    mode:Literal['all','any','minimum']='all'
    minimum_overlap:int=Field(default=1,ge=0)


class RelationCondition(Strict):
    relation_types:list[str]
    anchor_ids:list[str]
    direction:Literal['outgoing','incoming','both']='outgoing'
    exclude:bool=False


class Categorical(Strict):
    entities:Any
    conditions:list[CategoricalCondition]


class Numeric(Strict):
    entities:Any
    conditions:list[NumericCondition]


class Overlap(Strict):
    entities:Any
    conditions:list[OverlapCondition]


class Connected(Strict):
    entities:Any
    conditions:list[RelationCondition]


class AggregateRequest(Strict):
    operation:Literal['count','sum','min','max','average']
    field:str|None=None
    group_by:str|None=None


class Aggregation(Strict):
    items:Any
    request:AggregateRequest


MODELS={'lookup_entities':Lookup,'traverse_relations':Traverse,'project_properties':Projection,
        'filter_categorical':Categorical,'filter_numeric':Numeric,'filter_set_overlap':Overlap,
        'filter_relation_connected':Connected,'aggregate_values':Aggregation}
OUTPUTS={k:('rows' if k=='project_properties' else 'aggregate' if k=='aggregate_values' else 'entities') for k in MODELS}


class QueryBindings(Strict):
    root: str
    selectors: list[list[str]]
    output: list[str]
    values: list[Any]


def catalog(*, include_bindings=False):
    result={k:{'arguments':m.model_json_schema(),'output_type':OUTPUTS[k]} for k,m in MODELS.items()}
    if include_bindings:
        result['query_bindings']={'arguments':QueryBindings.model_json_schema(),'output_type':'values'}
    return result


def rows(value, *, identity=False):
    if isinstance(value,dict) and 'entities' in value:value=value['entities']
    if not isinstance(value,(list,tuple)):
        try:value=list(value)
        except TypeError:raise ContractError('INPUT_TYPE','Expected entity/row collection') from None
    result=[]
    for r in value:
        if not isinstance(r,dict):raise ContractError('INPUT_TYPE','Expected mapping rows')
        r=deepcopy(r)
        if identity:
            if not {'id','type'}<=r.keys():raise ContractError('INPUT_TYPE','Entity pipeline requires id/type; aggregate rows are not entities')
            if 'properties' not in r:
                r={'id':r['id'],'type':r['type'],'primary_key':r.get('primary_key',{}),
                   '_support_ids':r.get('_support_ids',[]),
                   'properties':{k:v for k,v in r.items() if k not in {'id','type','primary_key','_support_ids'}}}
            if not isinstance(r['properties'],dict):raise ContractError('INPUT_TYPE','properties must be a mapping')
        result.append(r)
    return result


def call(operator, arguments, graph):
    if operator not in MODELS:raise ContractError('UNKNOWN_OPERATOR',operator)
    args=MODELS[operator].model_validate(arguments).model_dump(exclude_none=True)
    if operator=='traverse_relations':
        unknown=set(args['start_entity_ids'])-{e['id'] for e in graph['entities']}
        if unknown:raise ContractError('UNKNOWN_ENTITY','Unknown traversal seeds: '+repr(sorted(unknown)))
    if operator=='lookup_entities' and args.get('primary_key'):
        requested=args.pop('primary_key')
        # Keys may be source properties or explicit composite-key metadata.
        selected=[e for e in graph['entities'] if all(e.get('primary_key',{}).get(k,e['properties'].get(k))==v for k,v in requested.items())]
        graph={**graph,'entities':selected}
    if 'entities' in args:args['entities']=rows(args['entities'],identity=True)
    if operator in ('project_properties','filter_numeric'):
        fields=args['property_names'] if operator=='project_properties' else [c['field'] for c in args['conditions']]
        unverified=[r for r in args['entities']
            if set(fields)&set(r.get('_unverified_properties',[]))]
        if unverified and operator=='filter_numeric':
            verified=[r for r in args['entities']
                if not set(fields)&set(r.get('_unverified_properties',[]))]
            if verified:args['entities']=verified
        if unverified and (operator=='project_properties' or not args['entities']):
            from .output_policy_v6 import unit_unknown_policy
            policy=unit_unknown_policy()
            issues=[issue for r in args['entities'] for issue in r.get('_quantity_issues',[])
                    if issue.get('predicate') in fields]
            detail='; '.join(
                issue['predicate']+
                (' fact='+issue['fact_id'] if policy.get('include_fact_id') else '')+
                (' reported_value='+str(issue['reported_value']) if policy.get('include_reported_value') else '')+
                (' unit='+str((issue.get('unit') or {}).get('unit','missing')) if policy.get('include_unit') else '')
                for issue in issues)
            raise ContractError('UNIT_UNKNOWN','Selected numeric field has unverified source units; cannot discard it as missing'+
                ('; '+detail if detail else ''))
    if operator=='aggregate_values':args['items']=rows(args['items'])
    if operator=='filter_relation_connected':
        known={e['id'] for e in graph['entities']}
        for c in args['conditions']:
            if not set(c['anchor_ids'])<=known:raise ContractError('UNKNOWN_ENTITY','Connectivity anchors must be actual entity IDs, not year labels')
    if operator in ('lookup_entities','traverse_relations','filter_relation_connected'):args['graph']=graph
    result=getattr(oak(),operator)(**args)
    if operator=='project_properties':
        by_id={r['id']:r for r in args['entities']}
        for r in result:
            source=by_id[r['id']]
            r['primary_key']=deepcopy(source.get('primary_key',{}))
            r['_support_ids']=list(source.get('_support_ids',[]))
    return result


def extract_runtime_slots(*,query,slot_specs,env_path=None,log_dir=None,task_context='',max_attempts=3,max_tokens=2000,backend=None):
    """Appendix-B public entry, with injectable backend for cached pipeline/tests."""
    if backend is not None:
        return oak().extract_runtime_slots(query=query,slot_specs=slot_specs,backend=backend,
                                           task_context=task_context,max_attempts=max_attempts)
    from dotenv import dotenv_values
    from pydantic import create_model
    from .model_client_v4 import ModelClient
    from . import sequential_schema_v4 as s
    root=Path(__file__).resolve().parents[2]
    env=dict(dotenv_values(env_path or root/'.env'));env['LLM_MAX_TOKENS']=str(max_tokens)
    client=ModelClient(env);cache=Path(log_dir or root/'outputs/runtime_slot_logs_v4')
    response_model=create_model('RuntimeSlotEnvelope',slots=(dict,...),__base__=Strict)
    class Backend:
        def ask(self,prompt,payload,stage):
            value,key=s.invoke(client,prompt,payload,response_model,lambda v:v,cache)
            return value
    try:
        return oak().extract_runtime_slots(query=query,slot_specs=slot_specs,backend=Backend(),
                                           task_context=task_context,max_attempts=max_attempts)
    finally:client.close()
