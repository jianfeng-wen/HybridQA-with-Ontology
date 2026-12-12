"""Apply archived question exclusions to reported metric denominators."""
import json
from pathlib import Path

from .question_archive_v6 import metric_excluded_question_ids


ROOT=Path(__file__).resolve().parents[2]
DEFAULT_POLICY=ROOT/'configs/metric_evaluation_policy_v1.json'


def load_policy(path=DEFAULT_POLICY):
    value=json.loads(Path(path).read_text(encoding='utf-8'))
    if value.get('version')!='metric-evaluation-policy-v1':
        raise ValueError('Unsupported metric evaluation policy')
    policies=value.get('policies') or {}
    required={'raw_all','optimization_eligible','source_conflict_controlled'}
    if set(policies)!=required:
        raise ValueError('Metric policy must define exactly the supported scopes')
    return value


def select_rows(rows,scope='raw_all',question_key='question_id'):
    load_policy()
    excluded=metric_excluded_question_ids(scope)
    selected=[row for row in rows if row.get(question_key) not in excluded]
    return selected,{'scope':scope,'excluded_ids':sorted(excluded),
        'input_count':len(rows),'included_count':len(selected)}
