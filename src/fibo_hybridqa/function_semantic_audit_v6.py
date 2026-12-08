"""Gold-free program/dataflow observations for Judge, never an admission gate."""
import ast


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
        observations = []
        for index, test in enumerate(tests):
            if test['function_id'] != fn['id']:
                continue
            observations.append({'test_index': index, 'execution_status': test.get('status'),
                                 'query_bound': test.get('arguments') is None,
                                 'purpose': test.get('purpose'),
                                 'value': test.get('result', {}).get('value')})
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
