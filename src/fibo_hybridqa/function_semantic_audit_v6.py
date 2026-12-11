"""Gold-free program/dataflow observations for Judge, never an admission gate."""
import ast
from collections import Counter
from copy import deepcopy

from .grounding_patterns_v6 import classify_grounding


def empty_result_diagnostic(function, trace, arguments):
    """Locate the first observed empty collection, without guessing its cause."""
    from .oak_runtime_v6 import resolve
    steps = {step['id']: step for step in function['steps']}
    values = {}
    for event in trace:
        if 'value' not in event:
            continue
        value = event['value']
        collection = value.get('entities') if isinstance(value, dict) else value
        if isinstance(collection, list) and not collection:
            step = steps[event['step_id']]
            try:
                resolved = resolve(step.get('arguments', {}), arguments, values)
                # Keep filter conditions, not a second copy of the full entity list.
                condition = {k: v for k, v in resolved.items() if k not in ('entities', 'items')}
                incoming = resolved.get('entities', resolved.get('items'))
                incoming = incoming.get('entities') if isinstance(incoming, dict) else incoming
                input_count = len(incoming) if isinstance(incoming, list) else None
                observed = []
                if step['operator'] == 'filter_categorical' and isinstance(incoming, list):
                    import json
                    for check in resolved.get('conditions', []):
                        field = check['field']
                        candidates = sorted({r.get('properties', r).get(field) for r in incoming
                                             if isinstance(r.get('properties', r).get(field), str)})
                        complete = len(candidates) <= 32 and len(json.dumps(candidates, ensure_ascii=False)) <= 4096
                        observed.append({'field': field, 'requested': check['values'],
                                         'candidate_count': len(candidates), 'complete': complete,
                                         'values': candidates if complete else None})
            except (KeyError, TypeError, ValueError, IndexError):
                condition = None
                input_count, observed = None, []
            return {'first_empty_step': event['step_id'], 'operator': event['operator'],
                    'arguments': arguments, 'resolved_conditions': condition, 'input_count': input_count,
                    'observed_field_values': observed,
                    'observation': 'First empty collection in execution order; inspect these constraints and source coverage. This alone does not prove a bug.'}
        values[event['step_id']] = value
    return None


def dependencies(value):
    if isinstance(value, dict):
        found = {value['$step']} if '$step' in value else set()
        return found | set().union(*(dependencies(v) for v in value.values()), set())
    if isinstance(value, list):
        return set().union(*(dependencies(v) for v in value), set())
    return set()


def audit(functions, tests):
    result = []
    for fn in functions:
        steps = {step['id']: step for step in fn['steps']}
        refs = {}
        for sid, step in steps.items():
            used = dependencies(step.get('arguments', {}))
            if step.get('expression'):
                used |= {n.id for n in ast.walk(ast.parse(step['expression'], mode='eval'))
                         if isinstance(n, ast.Name) and n.id in steps}
            refs[sid] = used
        reached, pending = set(), [fn['output_step']]
        while pending:
            sid = pending.pop()
            if sid in reached:
                continue
            reached.add(sid)
            pending.extend(refs.get(sid, set()))
        findings = []
        for sid, step in steps.items():
            if sid not in reached and step['operator'] in ('aggregate_values', 'calculate'):
                findings.append({'code': 'UNUSED_COMPUTATION', 'step_id': sid,
                                 'observation': 'This computation does not influence output_step; inspect claimed selection/aggregation semantics.'})
        grounding=classify_grounding(fn)
        if grounding['suggestion']:
            findings.append({
                'code':grounding['suggestion'],
                'step_id':fn['steps'][0]['id'],
                'observation':'A lookup followed only by collection filters/aggregation may be expressible as a specialized entity_records function.',
            })
        observations = []
        output_audit=[]
        for index, test in enumerate(tests):
            if test['function_id'] != fn['id']:
                continue
            adaptations=deepcopy(test.get('result',{}).get('output_adaptations',[]))
            for item in adaptations:
                output_audit.append({'test_index':index,**deepcopy(item)})
                findings.append({'code':item['code'].upper(),'test_index':index,
                    'observation':'Runtime output adaptation was applied with source provenance; inspect the audit row.'})
            observations.append({'test_index': index, 'execution_status': test.get('status'),
                                 'query_bound': test.get('arguments') is None,
                                 'purpose': test.get('purpose'),
                                 'value': test.get('result', {}).get('value'),
                                 'error_code': test.get('error_code'),
                                 'output_adaptations':adaptations,
                                 'parameter_extraction': test.get('parameter_extraction'),
                                 'empty_result_diagnostic': test.get('empty_result_diagnostic')})
            for step in test.get('result', {}).get('trace', test.get('function_trace', [])):
                original = steps.get(step['step_id'], {})
                args = original.get('arguments', {})
                value = step.get('value') or {}
                if (original.get('operator') == 'lookup_entities' and args.get('name_query') is not None
                        and isinstance(value, dict) and len(value.get('entities', [])) > 1):
                    findings.append({'code': 'MULTIPLE_NAME_MATCHES', 'step_id': step['step_id'],
                                     'test_index': index, 'count': len(value['entities']),
                                     'observation': 'Name lookup returned multiple candidates; uniqueness is not established.'})
        result.append({'function_id': fn['id'], 'findings': findings, 'tests': observations,
                       'output_audit':output_audit,
                       'output_audit_counts':dict(Counter(row['code'] for row in output_audit)),
                       'grounding_observation':grounding,
                       'uses_gold': False, 'affects_catalog_admission': False,
                       'semantics_verified': False})
    return result


def graph_value_observations(graph):
    """Expose source clauses for multi-valued literals without choosing an answer."""
    grouped = {}
    for fact in graph['data_facts']:
        key = (fact['subject'], fact['predicate'])
        grouped.setdefault(key, []).append(fact)
    return [{'subject': subject, 'predicate': predicate,
             'values': [{'value': f['value'], 'evidence': f['evidence']} for f in facts],
             'observation': 'Several source-backed values share this property; inspect identity, time and semantic role before scalar selection.'}
            for (subject, predicate), facts in grouped.items()
            if len({repr(f['value']) for f in facts}) > 1]
