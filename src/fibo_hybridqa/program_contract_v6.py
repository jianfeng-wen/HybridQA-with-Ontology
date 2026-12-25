"""Static collection/ID/record boundaries before any graph execution."""


def validate_program(function, schema=None):
    if schema is not None:
        from .temporal_function_contract_v6 import validate_conditions
        validate_conditions(function, schema)
    parameters = {p['name']: p['kind'] for p in function['parameters']}
    kinds = {}
    def kind(value):
        if isinstance(value, dict):
            if '$step' in value:
                result = kinds.get(value['$step'], 'unknown')
                if value.get('path') == ['entities'] and result == 'entities':return 'records'
                if value.get('path'):return 'unknown'
                return result
            if '$param' in value:return {'entity_ids':'ids','entity':'id','entity_records':'records','number':'scalar'}.get(parameters.get(value['$param']), 'scalar')
        if isinstance(value, list):
            return 'ids' if value and all(kind(v) == 'id' for v in value) else 'unknown'
        return 'unknown'
    for step in function['steps']:
        op, args = step['operator'], step['arguments']
        if op in ('union_ids','intersect_ids'):
            if not isinstance(args.get('collections'),list) or any(
                    kind(v) in ('entities','records','scalar','scalars','id') for v in args['collections']):
                raise ValueError('PROGRAM_TYPE '+step['id']+': '+op+' accepts ID lists only')
        if schema and op=='lookup_entities':
            data={p['id'] for p in schema['data_properties']}|{'name'}
            relations={p['id'] for p in schema['object_properties']}
            unknown=set(args.get('property_filters',{}))-data
            if unknown:
                raise ValueError('PROGRAM_SCHEMA '+step['id']+': property_filters accepts data properties only; invalid fields '+str(sorted(unknown))+'. Object relations '+str(sorted(unknown & relations))+' require traverse_relations/filter_relation_connected with ID anchors, not a property filter.')
        if op in ('select_ids','column_values') and kind(args.get('items')) in ('id','ids','scalar','scalars'):
            raise ValueError('PROGRAM_TYPE '+step['id']+': '+op+' needs entity/record rows. An entity parameter is already an ID; wrap it in a list for traversal, do not call select_ids on it.')
        if op in ('project_properties','filter_categorical','filter_numeric','filter_set_overlap','filter_relation_connected'):
            supplied = kind(args.get('entities'))
            if supplied in ('ids','id','scalar','scalars'):
                raise ValueError('PROGRAM_TYPE '+step['id']+': '+op+' needs entity/record rows, got '+supplied+
                    '. Use the original entity collection or lookup_entities(entity_ids=...) before projection/filtering.')
        if op in ('traverse_relations','lookup_entities'):
            field = 'start_entity_ids' if op == 'traverse_relations' else 'entity_ids'
            if field in args and kind(args[field]) in ('entities','records','scalar','scalars','id'):
                raise ValueError('PROGRAM_TYPE '+step['id']+': '+field+' needs a list of IDs; use select_ids on entity rows, or wrap one entity parameter in a list.')
        kinds[step['id']] = ('entities' if op in ('lookup_entities','traverse_relations','filter_categorical','filter_numeric','filter_set_overlap','filter_relation_connected')
            else 'records' if op == 'project_properties' else 'ids' if op in ('select_ids','union_ids','intersect_ids')
            else 'scalars' if op in ('column_values','query_bindings') else 'unknown')
    if function.get('answer_ready', True) and kinds.get(function['output_step']) in ('records','entities'):
        raise ValueError('PROGRAM_OUTPUT: Answer-ready output is entity records. Append column_values(items=..., field=<requested schema property>) to return scalar values. Do not invent map_values or flatten operators.')
    if function.get('output_kind')=='records' and kinds.get(function['output_step']) not in ('entities','records'):
        raise ValueError('PROGRAM_OUTPUT: records output requires an entity collection')
    if function.get('output_kind')=='records' and function.get('answer_ready',True):
        raise ValueError('PROGRAM_OUTPUT: records output must set answer_ready=false')
    return function
