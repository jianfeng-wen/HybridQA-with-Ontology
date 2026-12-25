"""Substitutability of declared participant types across Schema revisions."""
from . import sequential_schema_v4 as s


def report(previous, proposed):
    old_classes = {c['id']: (c.get('parents', []), c.get('equivalent_classes', [])) for c in previous['classes']}
    new_classes = {c['id']: (c.get('parents', []), c.get('equivalent_classes', [])) for c in proposed['classes']}
    hierarchy_changed = any(new_classes.get(cid) != parents for cid, parents in old_classes.items())
    checks, errors = [], []
    for kind in ('object_properties', 'data_properties'):
        after = {p['id']: p for p in proposed[kind]}
        for old in previous[kind]:
            new = after.get(old['id'])
            if new is None:
                continue  # Removal is governed by the existing migration/commit guard.
            for endpoint in ('domain', 'range') if kind == 'object_properties' else ('domain',):
                if old[endpoint] == new[endpoint] and not hierarchy_changed:
                    continue
                accepted = [cid for cid in old_classes if s.subclass(cid, old[endpoint], previous)]
                lost = [cid for cid in accepted if cid not in new_classes
                        or not s.subclass(cid, new[endpoint], proposed)]
                row = {'property_id': old['id'], 'endpoint': endpoint, 'before': old[endpoint],
                       'after': new[endpoint], 'previously_accepted_types': sorted(accepted),
                       'incompatible_types': sorted(lost), 'passed': not lost}
                checks.append(row)
                if lost:
                    errors.append(row)
    return {'version': 'participant-substitutability-v1', 'passed': not errors, 'checks': checks,
            'errors': errors, 'instance_semantics_verified': False}


def require_compatible(previous, proposed):
    result = report(previous, proposed)
    if not result['passed']:
        raise ValueError('SCHEMA_ENDPOINT_COMPATIBILITY: '+str(result['errors'])[:1600]+
            '. A wider endpoint needs actual superclass/equivalence paths for the old types. '
            'Do not equate unrelated classes. For changed meaning use a new predicate or explicit migration.')
    return result
