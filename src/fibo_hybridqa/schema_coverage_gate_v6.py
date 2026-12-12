"""Test-time gate: can the extended Schema and Graph realize the question's required needs?

The gate reuses the training-time requirements/coverage vocabulary, so an unusable
extension is detected before a graph is built and eight answering turns are spent.
It never edits the kernel, never answers, and never sees the reference answer.
"""
from . import sequential_schema_v4 as s
from .coverage_policy_v6 import Coverage, coverage_report


class CoverageEnvelope(s.Strict):
    coverage: list[Coverage]


HARD_STATUSES = ('unsupported', 'invalid_binding')


def schema_catalog(schema, description_chars=140):
    """Compact, kind-grouped view of the current Schema for the coverage mapper."""
    def text(value):
        value = value or ''
        return value if len(value) <= description_chars else value[:description_chars] + '...'
    return {
        'classes': [{'id': v['id'], 'label': v.get('label'), 'parents': v.get('parents', [])}
                    for v in schema.get('classes', [])],
        'object_properties': [{'id': v['id'], 'label': v.get('label'), 'domain': v.get('domain'),
                               'range': v.get('range')} for v in schema.get('object_properties', [])],
        'data_properties': [{'id': v['id'], 'label': v.get('label'), 'domain': v.get('domain'),
                             'datatype': v.get('datatype'), 'description': text(v.get('description'))}
                            for v in schema.get('data_properties', [])],
    }


def need_view(requirements):
    """Only what the mapper needs: identity, kind, description and quoted evidence."""
    return [{'id': n['id'], 'kind': n['kind'], 'description': n['description'],
             'required': n['required'],
             'quotes': [e['quote'] for e in n['evidence']]} for n in requirements['needs']]


def map_coverage(client, prompt, question, requirements, schema, cache):
    """Ask which existing Schema elements realize each need; one entry per need."""
    payload = {'question': question, 'needs': need_view(requirements),
               'schema': schema_catalog(schema)}

    def check(value):
        # Raises unless coverage declares exactly one entry per need.
        coverage_report(requirements, schema, value['coverage'])
        return value
    value, key = s.invoke(client, prompt, payload, CoverageEnvelope, check, cache)
    return value['coverage'], key


def decide(requirements, schema, coverage):
    """Block only on required needs that the Schema cannot express at all."""
    report = coverage_report(requirements, schema, coverage)
    required = {n['id'] for n in requirements['needs'] if n['required']}
    hard = [c for c in report['checks']
            if c['requirement_id'] in required and c['status'] in HARD_STATUSES]
    soft = [c for c in report['checks']
            if c['requirement_id'] in required and c['status'] == 'review_required']
    return {'blocked': bool(hard), 'hard_gaps': hard, 'soft_gaps': soft,
            'all_required_covered': report['all_required_covered'],
            'counts': report['counts'], 'checks': report['checks'],
            'required_needs': sorted(required), 'semantics_verified': report['semantics_verified']}


def gap_feedback(requirements, decision):
    """Plain-language gap list used to ask for one more additive patch."""
    needs = {n['id']: n for n in requirements['needs']}
    lines = []
    for check in decision['hard_gaps']:
        need = needs.get(check['requirement_id'], {})
        missing = ', '.join(check.get('missing_schema_ids') or []) or 'none named'
        lines.append('- '+str(check['requirement_id'])+' ['+str(need.get('kind', '?'))+'] '+
                     str(need.get('description', ''))+': status='+str(check['status'])+
                     '; reason='+str(check.get('reason') or 'none')+'; missing_ids='+missing)
    return '\n'.join(lines)


def element_kinds(schema):
    return {v['id']: kind for kind in ('classes', 'object_properties', 'data_properties')
            for v in schema.get(kind, [])}


def instance_counts(schema, graph, ids):
    """Graph instances per Schema element; classes count asserted subclasses."""
    from .oak_runtime_v6 import api
    kinds = element_kinds(schema)
    object_ids = {v['id'] for v in schema.get('object_properties', [])}
    counts = {}
    for element in ids:
        kind = kinds.get(element)
        if kind == 'classes':
            counts[element] = sum(1 for e in graph.get('entities', [])
                                  if api().subclass(e['class_id'], element, schema))
        elif kind == 'object_properties':
            counts[element] = sum(1 for f in graph.get('object_facts', []) if f['predicate'] == element)
        elif element in object_ids:
            counts[element] = sum(1 for f in graph.get('object_facts', []) if f['predicate'] == element)
        elif kind == 'data_properties':
            counts[element] = sum(1 for f in graph.get('data_facts', []) if f['predicate'] == element)
    return counts


def instance_gaps(schema, graph, decision):
    """Required needs that are Schema-covered but have zero graph instances.

    Conservative: a need is a gap only when every element it maps to has no
    instance in this graph, so a partially populated path is never blocked.
    """
    gaps = []
    for check in decision.get('checks', []):
        if check['status'] != 'covered' or not check.get('required'):
            continue
        counts = instance_counts(schema, graph, set(check['schema_ids']))
        if counts and not any(counts.values()):
            gaps.append({'requirement_id': check['requirement_id'],
                         'schema_ids': list(check['schema_ids']),
                         'instance_counts': counts})
    return gaps


def summary(decision, instance):
    """One record that says why the gate did or did not stop the question."""
    return {'blocked': bool(decision['blocked']),
            'schema_hard_gaps': [c['requirement_id'] for c in decision['hard_gaps']],
            'schema_soft_gaps': [c['requirement_id'] for c in decision['soft_gaps']],
            'instance_gaps': [g['requirement_id'] for g in instance],
            'all_required_covered': decision['all_required_covered'],
            'counts': decision['counts'],
            'stopped_before_build': bool(decision['blocked']),
            'stopped_before_answer': bool(decision['blocked'] or instance)}
