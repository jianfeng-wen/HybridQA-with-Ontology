"""Bounded graph-derived execution witnesses, never gold or QA metrics."""
from . import sequential_schema_v4 as s
from .domain_kernel_v6 import useful
from .oak_runtime_v6 import run_function


def fixtures(function, schema, graph, limit=3):
    """Extract single-slot exact filters, excluding thresholds and compound conditions."""
    if len(function['parameters']) != 1:
        return []
    spec = function['parameters'][0]
    ref = {'$param': spec['name']}
    if spec['kind'] not in ('string', 'number'):
        return []
    fields, classes = set(), set()
    for step in function['steps']:
        args = step.get('arguments') or {}
        if step['operator'] == 'lookup_entities':
            if args.get('name_query') == ref:
                classes.update(args.get('entity_types', []))
            fields.update(k for k, v in (args.get('property_filters') or {}).items() if v == ref)
        elif step['operator'] in ('filter_numeric', 'filter_categorical'):
            for cond in args.get('conditions', []):
                if not cond.get('exclude') and (cond.get('equals') == ref or cond.get('values') == [ref]):
                    fields.add(cond['field'])
    values = [e['label'] for e in graph['entities']
              if any(s.subclass(e['class_id'], c, schema) for c in classes)]
    values.extend(f['value'] for f in graph['data_facts'] if f['predicate'] in fields)
    valid = (str,) if spec['kind'] == 'string' else (float, int)
    choices = sorted({x for x in values if type(x) in valid and useful(x)}, key=str)
    return [{spec['name']: x} for x in choices[:limit]]


def witness(function, schema, graph):
    """Graph must already be enriched with the same schema."""
    args = fixtures(function, schema, graph)
    errors = []
    for i, values in enumerate(args, 1):
        try:
            result = run_function(function, values, schema, graph, prepared=True)
        except (ValueError, TypeError, IndexError, KeyError, ArithmeticError, SyntaxError) as exc:
            errors.append(str(exc).split(':', 2)[0] if hasattr(exc, 'code') else type(exc).__name__)
            continue
        if useful(result['value']) and result.get('fact_ids'):
            return {'status': 'supported', 'arguments_sha256': s.digest(values), 'tries': i,
                    'errors': errors, 'support_count': len(result['fact_ids'])}
    return {'status': 'no_witness' if args else 'no_fixture', 'tries': len(args), 'errors': errors}
