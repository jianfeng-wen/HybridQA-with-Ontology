"""Offline, fixed-cohort evaluation. Never infer a loss from an unobserved pair."""
from itertools import combinations
from math import isfinite
from statistics import fmean


def matrix_metrics(indices, arms, rows, missing):
    """missing maps (arm, n) to skipped, error or pending. Only terminal runs get full EM."""
    cohort = set(indices)
    if not cohort or len(cohort) != len(indices):
        raise ValueError("Empty or duplicate cohort")
    observed = {arm: {} for arm in arms}
    identities = {}
    for row in rows:
        arm, n = row['arm'], row['n']
        if arm not in observed or n not in cohort or n in observed[arm]:
            raise ValueError(f"Unexpected or duplicate result: {arm}/{n}")
        if identities.setdefault(n, row['question_id']) != row['question_id']:
            raise ValueError(f"Question identity mismatch: {n}")
        m = row['metrics']
        if m['em'] not in (0, 1) or not isfinite(m['f1']) or not 0 <= m['f1'] <= 1:
            raise ValueError(f"Invalid metrics: {arm}/{n}")
        observed[arm][n] = row

    per_arm = {}
    for arm, results in observed.items():
        absent = cohort - results.keys()
        if not results and not any((arm, n) in missing for n in absent):
            continue
        states = {kind: sorted(n for n in absent if missing.get((arm, n), 'pending') == kind)
                  for kind in ('skipped', 'error', 'pending')}
        if sum(map(len, states.values())) != len(absent):
            raise ValueError("Unknown missing state")
        values = list(results.values())
        totals = {k: sum(r['metrics'][k] for r in values) for k in ('em', 'f1')}
        per_arm[arm] = {
            'questions': len(cohort), 'observed': len(results), 'missing': states,
            'em_count': int(totals['em']), 'skipped': len(states['skipped']),
            'abstained': sum(bool(r['abstained']) for r in values),
            'answered_wrong': sum(not r['abstained'] and not r['metrics']['em'] for r in values),
            'turns': sum(r['turns'] for r in values),
            'errors': sum(len(r['errors']) for r in values),
            **{k: None if states['pending'] else v / len(cohort) for k, v in totals.items()},
            'conditional': {k: v / len(results) if results else None for k, v in totals.items()},
        }

    paired = {}
    for left, right in combinations(sorted(per_arm), 2):
        a, b = observed[left], observed[right]
        common = sorted(a.keys() & b.keys())
        def delta(n, metric):
            return a[n]['metrics'][metric] - b[n]['metrics'][metric]
        paired[f'{left} vs {right}'] = {
            'common': common, 'excluded': sorted(cohort - set(common)),
            'only_left': [n for n in common if delta(n, 'em') > 0],
            'only_right': [n for n in common if delta(n, 'em') < 0],
            'mean_delta': {k: fmean(delta(n, k) for n in common) if common else None
                           for k in ('em', 'f1')}}
    return per_arm, paired


def sum_costs(records):
    total = dict(requests=0, failed=0, seconds=0.0, usage={})
    for record in records:
        for k in ('requests', 'failed', 'seconds'):
            total[k] += record[k]
        for k, value in record['usage'].items():
            total['usage'][k] = total['usage'].get(k, 0) + value
    total['seconds'] = round(total['seconds'], 3)
    return total
