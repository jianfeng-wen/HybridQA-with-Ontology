"""Audited categorical specialization, distinct from memorized instance selectors."""
from . import sequential_schema_v4 as s


def declared(function, step, condition):
    return any(spec['step_id'] == step['id'] and spec['field'] == condition['field'] and
               spec['values'] == condition.get('values') and
               spec.get('exclude', False) == condition.get('exclude', False)
               for spec in function.get('fixed_filters', []))


def validate(function, schema, material, graph=None):
    properties = {p['id']: p for p in schema['data_properties']}
    steps = {step['id']: step for step in function['steps']}
    labels = {str(e['label']).strip().casefold() for e in (graph or {}).get('entities', [])}
    ids = {e['id'] for e in (graph or {}).get('entities', [])}
    seen = set()
    for spec in function.get('fixed_filters', []):
        step, field = steps.get(spec['step_id']), properties.get(spec['field'])
        if not field or field['datatype'] != 'string':
            raise ValueError('Fixed categorical specialization requires a string Schema property')
        if not step or step['operator'] != 'filter_categorical' or not any(
                declared({'fixed_filters': [spec]}, step, c) for c in step['arguments']['conditions']):
            raise ValueError('Fixed filter declaration must exactly match a categorical condition')
        key = (spec['step_id'], spec['field'])
        if key in seen:
            raise ValueError('Duplicate fixed filter declaration')
        seen.add(key)
        if not spec['rationale'].strip():
            raise ValueError('Fixed domain category requires a semantic rationale')
        if any(v in ids or v.strip().casefold() in labels for v in spec['values']):
            raise ValueError('Fixed filters cannot embed current graph entity IDs or entity names')
        s.check_evidence(spec['evidence'], material)
    return function
