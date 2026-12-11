"""Validated question archive for released-corpus unsupported cases."""
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY=ROOT/'configs/question_archive_v1.json'
ALLOWED_STATUSES={'corpus_unsupported_in_released_package'}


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
        if not row.get('reason','').strip() or not row.get('evidence'):
            raise ValueError('Archive entry needs a reason and evidence')
    return value


def load_registry(path=DEFAULT_REGISTRY):
    return validate_registry(json.loads(Path(path).read_text(encoding='utf-8')))


def archive_index(path=DEFAULT_REGISTRY):
    return {row['question_id']:row for row in load_registry(path)['entries']}


def archived_question_ids(path=DEFAULT_REGISTRY):
    return set(archive_index(path))
