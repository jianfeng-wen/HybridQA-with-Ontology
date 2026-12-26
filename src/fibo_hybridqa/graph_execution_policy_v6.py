"""Only structural execution failures block graph ingestion; quality is advisory."""

POLICY = 'structural-execution-only-v1'
BLOCKING_CODES = frozenset({
    'duplicate_entity_id', 'duplicate_fact_id', 'unknown_class', 'unknown_predicate',
    'unknown_entity', 'domain_range_mismatch', 'invalid_evidence', 'graph_validation',
})


def partition(issues):
    blocking, advisory = [], []
    for issue in issues:
        (blocking if issue.get('code') in BLOCKING_CODES else advisory).append(issue)
    return blocking, advisory


def execution_passed(quality):
    # Historical reports retain their original interpretation until rechecked.
    return bool(quality.get('execution_passed', quality.get('passed', False)))


def advisory_review(diagnosis):
    """LLM opinions cannot veto execution; deterministic execution gates remain."""
    return {**diagnosis, 'review_policy': POLICY,
        'issues': [{**issue, 'review_blocking': issue.get('blocking', False), 'blocking': False}
                   for issue in diagnosis.get('issues', [])]}
