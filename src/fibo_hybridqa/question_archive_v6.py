"""Validated question archive for released-corpus unsupported cases."""
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY=ROOT/'configs/question_archive_v1.json'
ALLOWED_STATUSES={'corpus_unsupported_in_released_package','question_source_conflict'}
ALLOWED_METRIC_POLICIES={'exclude_from_optimization_metrics','exclude_from_source_conflict_metrics'}


def validate_registry(value):
    if value.get('version')!='question-archive-v1':raise ValueError('Unsupported archive version')
    entries=value.get('entries',[])
    ids=[row.get('question_id') for row in entries]
    if any(not row for row in ids) or len(ids)!=len(set(ids)):
        raise ValueError('Archive question IDs must be present and unique')
    for row in entries:
        if row.get('status') not in ALLOWED_STATUSES:
            raise ValueError('Unsupported archive status: '+str(row.get('status')))
        if row.get('optimization_target') is not False:
            raise ValueError('Archived unsupported questions cannot be optimization targets')
        if row.get('metric_policy') not in ALLOWED_METRIC_POLICIES:
            raise ValueError('Unsupported archive metric policy: '+str(row.get('metric_policy')))
        if not row.get('reason','').strip() or not row.get('evidence'):
            raise ValueError('Archive entry needs a reason and evidence')
    return value


def load_registry(path=DEFAULT_REGISTRY):
    return validate_registry(json.loads(Path(path).read_text(encoding='utf-8')))


def archive_index(path=DEFAULT_REGISTRY):
    return {row['question_id']:row for row in load_registry(path)['entries']}


def archived_question_ids(path=DEFAULT_REGISTRY):
    return set(archive_index(path))


def metric_excluded_question_ids(scope,path=DEFAULT_REGISTRY):
    index=archive_index(path)
    if scope=='raw_all':return set()
    if scope=='optimization_eligible':
        return {question_id for question_id,row in index.items()
            if row.get('metric_policy')=='exclude_from_optimization_metrics'}
    if scope=='source_conflict_controlled':
        return set(index)
    raise ValueError('Unknown metric scope: '+str(scope))
