"""Cross-question execution reuse probes for records helpers and downstream tools."""
from decimal import Decimal

from . import sequential_schema_v4 as s
from .oak_runtime_v6 import numeric_value,run_function


def schema_ids(schema):
    return {x['id'] for values in schema.values() for x in values}


def compatible(function,schema):
    return set(function.get('schema_dependencies',[]))<=schema_ids(schema)


def probe_arguments(function,graph,schema):
    entities={e['id']:e for e in graph['entities']}
    args={}
    for param in function['parameters']:
        name=param['name']
        if param['kind']=='entity_records':continue
        if param['kind'] in ('string','entity'):
            match=None;match_index=None
            for index,step in enumerate(function['steps']):
                if step['operator']!='lookup_entities':continue
                ref=step.get('arguments',{}).get('name_query')
                if ref=={'$param':name}:
                    match=step;match_index=index;break
            if not match:return None
            types=match['arguments'].get('entity_types',[])
            candidates=[e for e in graph['entities']
                        if not types or any(s.subclass(e['class_id'],t,schema) for t in types)]
            traversal=None
            for step in function['steps'][match_index+1:]:
                if step['operator']=='traverse_relations' and step['arguments'].get('start_entity_ids'):
                    traversal=step;break
            if traversal:
                relation=(traversal['arguments'].get('relation_types') or [None])[0]
                direction=traversal['arguments'].get('direction','outgoing')
                linked={f['object'] if direction=='outgoing' else f['subject']
                        for f in graph['object_facts'] if f['predicate']==relation}
                connected=[e for e in candidates if e['id'] in linked]
                if connected:candidates=connected
            labels=[e['label'] for e in candidates]
            if not labels:return None
            args[name]=sorted(labels)[0]
        elif param['kind']=='number':
            field=None
            for step in function['steps']:
                if step['operator']!='filter_numeric':continue
                for condition in step.get('arguments',{}).get('conditions',[]):
                    if condition.get('equals')=={'$param':name}:
                        field=condition['field'];break
                if field:break
            if not field:return None
            values=[]
            for fact in graph['data_facts']:
                if fact['predicate']!=field:continue
                try:value=Decimal(numeric_value(fact))
                except (ValueError,ArithmeticError):value=Decimal(fact['value'])
                if value==value.to_integral_value():values.append(int(value))
            if not values:return None
            args[name]=sorted(set(values))[0]
        else:return None
    return args


def run_reuse(function,downstream,contexts):
    rows=[]
    for context_id,(schema,graph) in contexts.items():
        if not compatible(function,schema):continue
        args=probe_arguments(function,graph,schema)
        if args is None:
            rows.append({'context_id':context_id,'status':'probe_unavailable'});continue
        try:
            records=run_function(function,args,schema,graph)
            if not records['value']:
                rows.append({'context_id':context_id,'status':'empty'});continue
            final=run_function(downstream,{'input_records':records['value']},schema,graph)
            if not final['value']:
                rows.append({'context_id':context_id,'status':'empty_downstream',
                    'record_count':len(records['value'])});continue
            rows.append({'context_id':context_id,'status':'completed',
                'record_count':len(records['value']),'value':final['value'],
                'output_adaptations':final.get('output_adaptations',[])})
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            rows.append({'context_id':context_id,'status':'failed','error':str(exc)[:1200]})
    return rows
