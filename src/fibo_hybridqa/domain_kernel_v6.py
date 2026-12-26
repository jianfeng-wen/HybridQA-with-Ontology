"""Contracts for training a domain kernel. No gold values or Agent scores."""
from collections import defaultdict

from . import sequential_schema_v4 as s
from .hybridqa_data import sampled_source


def domain_sample(source):
    """Use every row for the bounded football corpus; profile even unsampled rows."""
    sample = sampled_source(source, sample_count=20)
    profile = defaultdict(list)
    headers = set(source['table']['header_rows'])
    for cell in source['table']['cells']:
        if cell['row'] not in headers:
            profile[cell['column']].append(cell)
    sample['column_profiles'] = []
    for column, cells in sorted(profile.items()):
        texts = [c['raw_text'].strip() for c in cells if c['raw_text'].strip()]
        sample['column_profiles'].append({
            'column': column, 'nonempty': len(texts), 'distinct': len(set(texts)),
            'linked': sum(bool(c['links']) for c in cells),
            'multiple_links': sum(len(c['links']) > 1 for c in cells),
        })
    info = sample['sampling']
    info['policy'] = 'all_rows' if info['sample_count'] == info['total_data_rows'] else 'uniform_20'
    return sample


def schema_breaks(previous, proposed):
    """Retiring IDs and changing core signatures requires an explicit migration."""
    fields = {
        'classes': ('primary_key',),
        'data_properties': ('domain', 'datatype', 'semantic_role', 'numeric_role', 'period_path', 'comparison_keys'),
        'object_properties': ('domain', 'range', 'semantic_role'),
        'constraints': ('class_id', 'property_id', 'kind', 'other_class', 'filler_class', 'count'),
    }
    changes = []
    for group, keys in fields.items():
        current = {item['id']: item for item in proposed.get(group, [])}
        for item in previous.get(group, []):
            other = current.get(item['id'])
            if other is None:
                changes.append({'id': item['id'], 'change': 'removed', 'group': group})
                continue
            changed = [k for k in keys if item.get(k) != other.get(k)]
            for k in ('parents', 'equivalent_classes', 'equivalent_properties',
                      'inverse_properties', 'superproperties'):
                if set(item.get(k, [])) - set(other.get(k, [])):
                    changed.append(k)
            if changed:
                changes.append({'id': item['id'], 'change': 'signature', 'fields': changed})
    return changes


def guard_schema(previous, proposed):
    changes = schema_breaks(previous, proposed)
    if changes:
        raise ValueError('Protect committed schema IDs and signatures. Add new roles instead: '
                         + str(changes[:6]))
    return proposed


def useful(value):
    if isinstance(value, list):
        return any(useful(x) for x in value)
    if isinstance(value, dict):
        return any(useful(x) for x in value.values())
    return value is not None and not (isinstance(value, str) and not value.strip())


def transition(previous_schema, previous_functions, candidate, regressions, logical_ok):
    """Accept S and F together. Compare versioned execution receipts, never QA labels."""
    before = {fn['id']: s.digest(fn) for fn in previous_functions}
    after = {fn['id']: s.digest(fn) for fn in candidate['functions']}
    changes = schema_breaks(previous_schema, candidate['schema'])
    dropped = sorted(before.keys() - after.keys())
    updated = sorted(fid for fid in after if before.get(fid) != after[fid])
    untested = []
    for fid in updated:
        tests = [r for r in candidate['tests'] if r['function_id'] == fid
                 and r.get('definition_sha256') == after[fid]]
        if (not tests or any(r['status'] != 'passed' for r in tests)
                or not any(useful(r['result']['value']) and r['result'].get('fact_ids') for r in tests)):
            untested.append(fid)
    graph = candidate['graph']
    quality = graph.get('graph_quality', {})
    from .graph_execution_policy_v6 import execution_passed
    blockers = [k for k, failed in (
        ('logic', not logical_ok), ('schema_migration', bool(changes)),
        ('function_removal', bool(dropped)), ('execution_receipt', bool(untested)),
        ('duplicate_function_id', len(after) != len(candidate['functions'])),
        ('graph_quality', not execution_passed(quality)), ('empty_graph', not graph.get('entities')),
        ('execution_regression', bool(regressions))) if failed]
    return {'schema_status': 'rejected' if blockers else 'adopted',
            'function_status': 'pending' if blockers else 'adopted',
            'blockers': blockers, 'logical_ok': logical_ok, 'acceptance_basis': 'joint_contract_v1',
            'uses_em_f1': False, 'schema_breaks': changes, 'removed_ids': dropped,
            'updated_ids': updated, 'missing_positive_receipt': untested,
            'execution_regression_diagnostics': regressions,
            'constraint_issues': graph.get('constraint_issues', []),
            'schema_sha256': s.digest(candidate['schema']), 'functions_sha256': s.digest(candidate['functions'])}
