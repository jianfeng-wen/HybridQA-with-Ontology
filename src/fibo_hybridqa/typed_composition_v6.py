"""Typed operator contracts and deterministic, provenance-preserving shape adapters."""
import ast
from copy import deepcopy

from .function_models_v4 import HELPERS, FunctionDef, template_types
from .operator_contracts import catalog as base_catalog
from .program_contract_v6 import validate_program

SIGNATURES = {
    'lookup_entities': ({'entity_ids': 'ids'}, 'entities'),
    'traverse_relations': ({'start_entity_ids': 'ids'}, 'entities'),
    'project_properties': ({'entities': 'rows'}, 'records'),
    'filter_categorical': ({'entities': 'rows'}, 'entities'),
    'filter_numeric': ({'entities': 'rows'}, 'entities'),
    'filter_set_overlap': ({'entities': 'rows'}, 'entities'),
    'filter_relation_connected': ({'entities': 'rows', 'conditions[].anchor_ids': 'ids'}, 'entities'),
    'aggregate_values': ({'items': 'rows_or_numbers'}, 'aggregate'),
    'select_ids': ({'items': 'rows'}, 'ids'),
    'union_ids': ({'collections[]': 'ids'}, 'ids'),
    'intersect_ids': ({'collections[]': 'ids'}, 'ids'),
    'column_values': ({'items': 'rows', 'field': 'data_property_id_or_entity_label'}, 'scalars'),
    'select_value': ({'items': 'collection_or_aggregate', 'field': 'optional_data_property_id',
                      'ignore_missing': 'optional_boolean'}, 'scalar'),
    'format_values': ({'items': 'scalar_or_scalars', 'style': 'number|text|percent',
                       'decimals': 'optional_integer'}, 'same_cardinality'),
    'text_span': ({'text': 'string', 'start_after': 'optional_unique_marker',
                   'end_before': 'optional_unique_marker', 'if_missing': 'optional_unchanged'}, 'scalar'),
    'calculate': ({}, 'scalar'),
    'lookup_fact': ({}, 'scalar'),
    'lookup_schema': ({}, 'scalar'),
    'query_bindings': ({'root': 'schema_class_id', 'selectors': 'literal_predicate_paths',
                        'output': 'literal_predicate_path', 'values': 'one_literal_per_selector_path'}, 'scalars'),
}


def catalog():
    result = base_catalog(include_bindings=True)
    for name, (required, optional) in HELPERS.items():
        result.setdefault(name, {'arguments': {'type': 'object',
            'properties': {key: {} for key in sorted(required | optional)},
            'required': sorted(required), 'additionalProperties': False}})
    shapes = {'entities': {'entities': [{'id': 'entity_id', 'type': 'class_id', 'properties': {}}],
                           'relations': []},
              'records': [{'id': 'entity_id', 'type': 'class_id', 'properties': {}}],
              'ids': ['entity_id'], 'scalars': ['literal'], 'scalar': 'literal',
              'aggregate': {'value': 'number_or_group_rows'}}
    for name, (inputs, output) in SIGNATURES.items():
        result[name].update(input_types=inputs, output_type=output,
                            output_shape=deepcopy(shapes.get(output, output)))
    result['query_bindings']['semantics'] = (
        'Conjunctive equality query over S/G. root is a Schema class ID, selectors and output '
        'are fixed Schema predicate paths ending in literals; len(values)==len(selectors). '
        'Not a list union, not a reference to prior step names, not an arbitrary join operator.')
    result['union_ids']['semantics'] = (
        'Stable deduplication of ID lists already obtained from G; preserves input provenance. '
        'No entity matching, guessing, ranking, or scalar-value conversion.')
    result['intersect_ids']['semantics'] = (
        'AND: keep IDs present in every input list, in first-list order. Use to satisfy simultaneous '
        'constraints such as identity AND context. union_ids means OR and cannot enforce both constraints.')
    result['select_value']['semantics'] = 'Requires exactly one value; never silently choose the first candidate.'
    return result


def compile_function(function, schema):
    """Lower only deterministic representation changes; never repair query meaning."""
    result = FunctionDef.model_validate(function).model_dump()
    reserved = {p['name'] for p in result['parameters']} | {s['id'] for s in result['steps']}
    params = {p['name']: p['kind'] for p in result['parameters']}
    kinds, steps, adaptations = {}, [], []

    def kind(value):
        if isinstance(value, dict) and '$param' in value:
            return {'entity': 'id', 'entity_ids': 'ids', 'entity_records': 'records'}.get(
                params.get(value['$param']), 'scalar')
        if isinstance(value, dict) and '$step' in value:
            known = kinds.get(value['$step'], 'unknown')
            if value.get('path') == ['entities'] and known == 'entities':
                return 'records'
            return 'unknown' if value.get('path') else known
        return 'unknown'

    def adapt(value, expected, consumer, field):
        actual = kind(value)
        if expected == 'ids' and actual in ('scalar', 'scalars'):
            raise ValueError('PROGRAM_TYPE '+consumer+': '+field+
                ' requires entity IDs, not literal values. Resolve names/dates with lookup_entities '
                'and select_ids; query_bindings returns literal values, never root IDs.')
        if expected == 'ids' and actual == 'id':
            adaptations.append({'consumer': consumer, 'field': field, 'conversion': 'id_to_ids',
                                'original': deepcopy(value), 'compiled': [deepcopy(value)]})
            return [value]
        operator = ('select_ids' if expected == 'ids' and actual in ('entities', 'records') else
                    'lookup_entities' if expected == 'rows' and actual == 'ids' else None)
        if operator is None:
            return value
        suffix = 1
        while f'adapt_{consumer}_{suffix}' in reserved:
            suffix += 1
        sid = f'adapt_{consumer}_{suffix}'
        reserved.add(sid)
        args = {'items': value} if operator == 'select_ids' else {'entity_ids': value, 'fuzzy': False}
        steps.append({'id': sid, 'operator': operator, 'arguments': args})
        kinds[sid] = SIGNATURES[operator][1]
        ref = {'$step': sid}
        adaptations.append({'consumer': consumer, 'field': field, 'conversion': operator,
                            'original': deepcopy(value), 'compiled': ref})
        return ref

    for step in result['steps']:
        args, op = step['arguments'], step['operator']
        if op in ('filter_categorical', 'filter_set_overlap'):
            for condition in args['conditions']:
                if kind(condition['values']) == 'scalar':
                    old = condition['values']
                    condition['values'] = [old]
                    adaptations.append({'consumer': step['id'], 'field': 'conditions[].values',
                        'conversion': 'scalar_to_list', 'original': old, 'compiled': [old]})
        for field, expected in SIGNATURES[op][0].items():
            if expected not in ('rows', 'ids'):
                continue
            if field == 'conditions[].anchor_ids':
                for condition in args.get('conditions', []):
                    condition['anchor_ids'] = adapt(condition['anchor_ids'], expected, step['id'], field)
            elif field == 'collections[]':
                args['collections'] = [adapt(v, expected, step['id'], field) for v in args['collections']]
            elif field in args:
                args[field] = adapt(args[field], expected, step['id'], field)
        steps.append(step)
        kinds[step['id']] = SIGNATURES[op][1]
    result['steps'] = steps
    result = FunctionDef.model_validate(result).model_dump()
    validate_program(result, schema)
    template_types(result, schema)
    live = output_dependencies(result)
    unused = sorted(set(params)-set(live['parameters']))
    if unused:
        raise ValueError('PROGRAM_DATAFLOW: parameters do not influence output: '+', '.join(unused)+
                         '. Keep each requested selector on the path to the returned value; dead lookup branches do not constrain answers.')
    return result, {'version': 'typed-shape-lowering-v1', 'adaptations': adaptations,
                    'output_dependencies': live,
                    'scope_warnings': scope_warnings(result),
                    'changes_query_semantics': False}


def output_dependencies(function):
    """Backward program slicing: mentioning a selector on a dead branch is insufficient."""
    steps = {step['id']: step for step in function['steps']}
    parameters = {p['name'] for p in function['parameters']}
    live_steps, live_params = set(), set()

    def value_refs(value):
        if isinstance(value, dict):
            if '$step' in value:
                visit(value['$step'])
            if '$param' in value:
                live_params.add(value['$param'])
            for item in value.values():
                value_refs(item)
        elif isinstance(value, list):
            for item in value:
                value_refs(item)

    def visit(sid):
        if sid in live_steps or sid not in steps:
            return
        live_steps.add(sid)
        step = steps[sid]
        value_refs(step['arguments'])
        if step.get('parameter'):
            live_params.add(step['parameter'])
        if step.get('expression'):
            for node in ast.walk(ast.parse(step['expression'], mode='eval')):
                if isinstance(node, ast.Name):
                    if node.id in parameters:
                        live_params.add(node.id)
                    elif node.id in steps:
                        visit(node.id)
    visit(function['output_step'])
    return {'parameters': sorted(live_params), 'steps': sorted(live_steps),
            'dead_steps': sorted(set(steps)-live_steps), 'semantics_verified': False}


def scope_warnings(function):
    warnings = []
    for step in function['steps']:
        if step['operator'] != 'union_ids':
            continue
        branches = []
        for ref in step['arguments']['collections']:
            if isinstance(ref, dict) and '$step' in ref:
                branches.append(output_dependencies({**function, 'output_step': ref['$step']})['parameters'])
            elif isinstance(ref, dict) and '$param' in ref:
                branches.append([ref['$param']])
        if len({tuple(b) for b in branches}) > 1:
            warnings.append({'step_id': step['id'], 'branch_parameters': branches,
                'warning': 'Union means OR and can lose conjunctive selectors. Use intersect_ids for simultaneous constraints; retain union only for intended alternatives.'})
    return warnings
