"""Deterministic Repair-side split at a validated entity_records boundary."""
from copy import deepcopy


def _refs(value,key):
    if isinstance(value,dict):
        found={value[key]} if key in value else set()
        return found|set().union(*(_refs(v,key) for v in value.values()),set())
    if isinstance(value,list):return set().union(*(_refs(v,key) for v in value),set())
    return set()


def _replace_boundary(value,boundary,parameter):
    if isinstance(value,dict):
        if value.get('$step')==boundary:return {'$param':parameter}
        return {k:_replace_boundary(v,boundary,parameter) for k,v in value.items()}
    if isinstance(value,list):return [_replace_boundary(v,boundary,parameter) for v in value]
    return value


def _entity_class(step_id,steps,schema):
    step=steps[step_id];op=step['operator'];args=step.get('arguments',{})
    if op=='lookup_entities':
        classes = args.get('entity_types') or []
        return classes[0] if len(classes) == 1 else None
    if op in ('filter_numeric','filter_categorical','filter_set_overlap','filter_relation_connected'):
        ref=args.get('entities',args.get('items'))
        return _entity_class(ref['$step'],steps,schema) if isinstance(ref,dict) and '$step' in ref else None
    if op=='select_ids':
        ref=args.get('items')
        return _entity_class(ref['$step'],steps,schema) if isinstance(ref,dict) and '$step' in ref else None
    if op=='traverse_relations':
        relations = args.get('relation_types') or []
        if len(relations) != 1 or args.get('direction') not in ('incoming', 'outgoing'):
            return None
        if args.get('include_starting_entities') or args.get('max_depth', 1) != 1:
            return None
        relation = relations[0]
        prop=next((p for p in schema['object_properties'] if p['id']==relation),None)
        if not prop:return None
        return prop['range'] if args.get('direction')=='outgoing' else prop['domain']
    return None


def split_pipeline(function,boundary_step_id,helper_id,downstream_id,schema):
    steps={step['id']:step for step in function['steps']}
    order=[step['id'] for step in function['steps']]
    if boundary_step_id not in steps:raise ValueError('Unknown boundary step')
    index=order.index(boundary_step_id)
    prefix_ids=set(order[:index+1]);suffix=deepcopy(function['steps'][index+1:])
    if any(p['name'] == 'input_records' for p in function['parameters']):
        raise ValueError('Reserved boundary parameter already exists')
    leaking = _refs(suffix, '$step') & (prefix_ids - {boundary_step_id})
    if leaking:
        raise ValueError('Suffix needs an additional prefix output')
    if function.get('output_step') != order[-1]:
        raise ValueError('Do not change the selected program output')
    if not suffix:raise ValueError('Boundary must precede downstream steps')
    helper_params=[]
    used_prefix=set().union(*(_refs(step.get('arguments',{}),'$param') for step in function['steps'][:index+1]),set())
    for param in function['parameters']:
        if param['name'] in used_prefix:helper_params.append(deepcopy(param))
    used_suffix=set().union(*(_refs(step.get('arguments',{}),'$param') for step in suffix),set())
    suffix_params=[deepcopy(p) for p in function['parameters'] if p['name'] in used_suffix]
    class_id=_entity_class(boundary_step_id,steps,schema)
    if not class_id:raise ValueError('Could not determine boundary entity class')
    record_param={'name':'input_records','kind':'entity_records','class_id':class_id,
        'property_id':None,'description':'Observed '+class_id+' records from the upstream helper.',
        'required':True,'default':None,'nullable':False,'slot':None,'resolver':None}
    suffix=[{**step,'arguments':_replace_boundary(step.get('arguments',{}),boundary_step_id,'input_records')}
            for step in suffix]
    # If the first downstream step requires IDs instead of records, insert select_ids.
    first=suffix[0]
    ref=first.get('arguments',{}).get('start_entity_ids')
    if first['operator']=='traverse_relations' and ref=={'$param':'input_records'}:
        suffix.insert(0,{'id':'input_ids','operator':'select_ids',
            'arguments':{'items':{'$param':'input_records'}},'parameter':None,'expression':None})
        suffix[1]['arguments']['start_entity_ids']={'$step':'input_ids'}
    helper={**deepcopy(function),'id':helper_id,
        'label':class_id+' records before '+function['label'],
        'description':'Return reusable '+class_id+' entity records from the validated pipeline boundary.',
        'parameters':helper_params,'steps':deepcopy(function['steps'][:index+1]),
        'output_step':boundary_step_id,'output_kind':'records','answer_ready':False}
    downstream={**deepcopy(function),'id':downstream_id,
        'label':function['label']+' from '+class_id+' records',
        'description':function['description']+' Consumes already observed '+class_id+' records.',
        'parameters':[record_param,*suffix_params],'steps':suffix,
        'output_step':suffix[-1]['id']}
    return helper,downstream
