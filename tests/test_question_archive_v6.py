import json

import pytest

from fibo_hybridqa.question_archive_v6 import (archive_index,metric_excluded_question_ids,
    validate_registry)


def test_registry_indexes_known_corpus_unsupported_question():
    index=archive_index()
    row=index['hybridqa:train:027bdff563ffda91']
    assert row['optimization_target'] is False
    assert row['status']=='corpus_unsupported_in_released_package'
    conflict=index['hybridqa:train:3328b65cda1b542f']
    assert conflict['status']=='question_source_conflict'
    assert conflict['metric_policy']=='exclude_from_source_conflict_metrics'


def test_registry_rejects_optimization_target_and_duplicate_ids():
    base={'version':'question-archive-v1','entries':[{'question_id':'q','status':
        'corpus_unsupported_in_released_package','optimization_target':False,
        'metric_policy':'exclude_from_optimization_metrics',
        'reason':'missing source','evidence':['audit.json']}]}
    assert validate_registry(base)
    bad=json.loads(json.dumps(base));bad['entries'][0]['optimization_target']=True
    with pytest.raises(ValueError,match='cannot be optimization targets'):
        validate_registry(bad)
    duplicate=json.loads(json.dumps(base));duplicate['entries'].append(base['entries'][0])
    with pytest.raises(ValueError,match='present and unique'):
        validate_registry(duplicate)


def test_metric_scopes_apply_archive_policies():
    assert metric_excluded_question_ids('raw_all')==set()
    optimization=metric_excluded_question_ids('optimization_eligible')
    controlled=metric_excluded_question_ids('source_conflict_controlled')
    assert 'hybridqa:train:027bdff563ffda91' in optimization
    assert 'hybridqa:train:3328b65cda1b542f' not in optimization
    assert {'hybridqa:train:027bdff563ffda91','hybridqa:train:3328b65cda1b542f'}<=controlled
