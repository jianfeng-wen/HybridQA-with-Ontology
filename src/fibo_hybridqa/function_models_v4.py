"""Function/slot contracts, independent of domain class and predicate names."""
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .operator_contracts import MODELS, ContractError


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')


class SlotSpec(Strict):
    type:Literal['string','number','boolean','array']='string'
    description:str
    enum:list[Any]|None=None


class EntityResolver(Strict):
    class_id:str
    property_id:str|None=None
    match:Literal['exact','name']='exact'
    min_score:float=Field(default=.8,ge=0,le=1)


class Parameter(Strict):
    name:str=Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    kind:Literal['fact','number','schema_element','string','entity','entity_ids','entity_records','boolean']
    class_id:str|None=None
    property_id:str|None=None
    description:str
    required:bool=True
    default:Any=None
    nullable:bool=False
    slot:SlotSpec|None=None
    resolver:EntityResolver|None=None

    @model_validator(mode='after')
    def optional_default(self):
        if not self.required and self.default is None and not self.nullable:
            raise ValueError('Optional parameter needs a default or nullable=true')
        if self.kind in ('entity','entity_ids') and self.slot and not self.resolver:
            raise ValueError('Entity slots require a declared schema-based resolver')
        if self.kind=='entity_records':
            if not self.class_id:raise ValueError('entity_records requires class_id')
            if self.slot:raise ValueError('entity_records must come from an observed result, not a query slot')
        if self.resolver and self.kind not in ('entity','entity_ids'):
            raise ValueError('Only entity/entity_ids parameters may have a resolver; number slots remain numeric values')
        return self


HELPERS={
 'union_ids':({'collections'},set()),
 'intersect_ids':({'collections'},set()),
 'query_bindings':({'root','selectors','output','values'},set()),
 'select_value':({'items'},{'field','ignore_missing'}),'select_ids':({'items'},set()),
 'column_values':({'items','field'},set()),
 'format_values':({'items','style'},{'decimals'}),
 'text_span':({'text'},{'start_after','end_before','if_missing'}),
 'calculate':(set(),set()),'lookup_fact':(set(),set()),'lookup_schema':(set(),set())}


class FunctionStep(Strict):
    id:str=Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    operator:Literal['lookup_fact','lookup_schema','calculate','lookup_entities','traverse_relations',
        'project_properties','filter_categorical','filter_numeric','filter_set_overlap',
        'filter_relation_connected','aggregate_values','select_value','select_ids','column_values','format_values','text_span','query_bindings','union_ids','intersect_ids']
    arguments:dict=Field(default_factory=dict)
    parameter:str|None=None
    expression:str|None=None

    @model_validator(mode='after')
    def shape(self):
        if self.operator in MODELS:
            fields=MODELS[self.operator].model_fields
            required={k for k,v in fields.items() if v.is_required()}
            allowed=set(fields)
        else:
            required,optional=HELPERS[self.operator];allowed=required|optional
        if not required<=self.arguments.keys() or self.arguments.keys()-allowed:
            raise ValueError(f'{self.operator} arguments: required={sorted(required)}, allowed={sorted(allowed)}; got={sorted(self.arguments)}')
        if self.operator in ('lookup_fact','lookup_schema') and not self.parameter:raise ValueError('Lookup helper requires parameter')
        if self.operator=='calculate' and not self.expression:raise ValueError('calculate requires expression')
        return self


class FixedFilter(Strict):
    step_id: str
    field: str
    values: list[str] = Field(min_length=1)
    exclude: bool = False
    rationale: str = Field(min_length=1)
    evidence: list[dict] = Field(min_length=1)


class TemporalCondition(Strict):
    step_id: str
    class_id: str
    property_id: str
    values: Any
    exclude: bool = False


class FunctionDef(Strict):
    id:str=Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    label:str
    description:str
    evidence:list[dict]=Field(min_length=1)
    origin:Literal['explicit','modeling_inference']='modeling_inference'
    parameters:list[Parameter]
    steps:list[FunctionStep]=Field(min_length=1,max_length=32)
    output_step:str
    output_kind:Literal['numeric','text','list','records']
    answer_ready:bool=True
    semantic_task:Literal['lookup','definition','difference','ratio','sum','average','list','comparison']='lookup'
    schema_dependencies:list[str]
    fixed_filters: list[FixedFilter] = Field(default_factory=list)
    temporal_conditions: list[TemporalCondition] = Field(default_factory=list)

    @model_validator(mode='after')
    def grounding_output(self):
        if self.output_kind=='records' and self.answer_ready:
            raise ValueError('OUTPUT_TYPE: records output must set answer_ready=false')
        return self


class FunctionTest(Strict):
    function_id:str
    arguments:dict|None=None
    purpose:str
    answers_question:bool=False
    expectation:Literal['executes','empty','nonempty']='executes'


class FunctionPatch(Strict):
    upsert:list[FunctionDef]=Field(default_factory=list)
    remove_ids:list[str]=Field(default_factory=list)
    tests:list[FunctionTest]=Field(default_factory=list)
    rationale:str=Field(min_length=1,max_length=2000)


def template_types(function,schema=None):
    """Check concrete argument structures after resolving typed symbolic refs."""
    params={p['name']:p for p in function['parameters']}
    values={}
    def dummy(kind):
        return {'number':1,'boolean':True,'entity_ids':['entity'],'entity_records':[{'id':'entity','type':'class','properties':{}}],
                'entity':'entity','schema_element':'schema','fact':'fact'}.get(kind,'selector')
    def resolve(value):
        if isinstance(value,dict):
            if '$param' in value or '$step' in value:
                if set(value)-{'$param','$step','path'} or ('$param' in value)==('$step' in value):raise ValueError('Invalid reference syntax')
                key=value.get('$param',value.get('$step'))
                result=dummy(params[key]['kind']) if '$param' in value else values[key]
                for part in value.get('path',[]):
                    if isinstance(result,dict) and part not in result:
                        result='selector'  # Schema-dependent property values are checked at runtime.
                    else:result=result[part]
                return result
            return {k:resolve(v) for k,v in value.items()}
        if isinstance(value,list):return [resolve(v) for v in value]
        return value
    for step in function['steps']:
        if step['id'] in values or step['id'] in params:raise ValueError('Duplicate/shadowed step ID')
        try:args=resolve(step['arguments'])
        except (KeyError,IndexError,TypeError) as e:raise ValueError('Invalid/forward reference in '+step['id']+': '+str(e)) from None
        op=step['operator']
        if op in ('lookup_fact','lookup_schema'):
            expected='fact' if op=='lookup_fact' else 'schema_element'
            if step['parameter'] not in params or params[step['parameter']]['kind']!=expected:
                raise ValueError(op+' requires a '+expected+' parameter, not an entity or arbitrary string')
        if op in MODELS:MODELS[op].model_validate(args)
        if schema and op=='lookup_entities':
            props={p['id']:p for p in schema['data_properties']}
            for field,raw in step['arguments'].get('property_filters',{}).items():
                if field in props and props[field]['datatype'] in ('integer','decimal') and isinstance(raw,dict) and '$param' in raw:
                    if params[raw['$param']]['kind']!='number':
                        raise ValueError('Numeric property filter '+field+' needs a number slot, not a resolved entity ID; use entity IDs directly as relation anchors')
        if op=='query_bindings':
            from .query_bindings_v6 import compile_query
            raw=step['arguments']
            if not isinstance(raw['root'],str) or not all(isinstance(p,list) and all(isinstance(x,str) for x in p)
                    for p in raw['selectors']+[raw['output']]):
                raise ValueError('Query paths and root must be fixed Schema identifiers')
            if not isinstance(args['values'],list) or len(args['values'])!=len(raw['selectors']):
                raise ValueError('Query requires one value per selector')
            if schema:
                compile_query(schema,{**raw,'gaps':[]})
                needed={raw['root']}|{x.removeprefix('^') for p in raw['selectors']+[raw['output']] for x in p}
                if not needed<=set(function['schema_dependencies']):
                    raise ValueError('Query schema_dependencies must include root and every path predicate')
        if op in ('lookup_entities','traverse_relations','filter_categorical','filter_numeric','filter_set_overlap','filter_relation_connected'):
            values[step['id']]={'entities':[{'id':'entity','type':'class','properties':{}}],'relations':[]}
        elif op=='project_properties':values[step['id']]=[{'id':'entity','type':'class'}]
        elif op=='aggregate_values':values[step['id']]={'value':[] if args['request'].get('group_by') else 1}
        elif op in ('union_ids','intersect_ids'):
            if not isinstance(args['collections'],list) or any(not isinstance(v,list) for v in args['collections']):
                raise ValueError(op+' requires a list of ID lists')
            values[step['id']]=['entity']
        elif op in ('select_ids','column_values','query_bindings'):values[step['id']]=['selector']
        elif op=='format_values':values[step['id']]=['selector'] if isinstance(args['items'],list) else 'selector'
        elif op=='text_span':values[step['id']]='selector'
        else:values[step['id']]=1 if op in ('calculate','select_value','lookup_fact') else 'selector'
    if function['output_step'] not in values:raise ValueError('Unknown output_step')
    final=values[function['output_step']]
    if function['output_kind'] in ('numeric','text') and isinstance(final,(list,dict)):
        raise ValueError('OUTPUT_TYPE: '+function['output_kind']+' function returns a collection; group/deduplicate then select exactly one scalar')
    if function['output_kind']=='list' and not isinstance(final,list):
        raise ValueError('OUTPUT_TYPE: list function requires a list-producing output step')
    if function['output_kind']=='records':
        if function.get('answer_ready',True):
            raise ValueError('OUTPUT_TYPE: records functions must set answer_ready=false')
        if not isinstance(final,(list,dict)):
            raise ValueError('OUTPUT_TYPE: records function requires an entity collection output')
