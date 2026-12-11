import json

import pytest

from fibo_hybridqa.question_archive_v6 import archive_index,validate_registry


def test_registry_indexes_known_corpus_unsupported_question():
    index=archive_index()
    row=index['hybridqa:train:027bdff563ffda91']
    assert row['optimization_target'] is False
    assert row['status']=='corpus_unsupported_in_released_package'


def test_registry_rejects_optimization_target_and_duplicate_ids():
    base={'version':'question-archive-v1','entries':[{'question_id':'q','status':
        'corpus_unsupported_in_released_package','optimization_target':False,
        'reason':'missing source','evidence':['audit.json']}]}
    assert validate_registry(base)
    bad=json.loads(json.dumps(base));bad['entries'][0]['optimization_target']=True
    with pytest.raises(ValueError,match='cannot be optimization targets'):
        validate_registry(bad)
    duplicate=json.loads(json.dumps(base));duplicate['entries'].append(base['entries'][0])
    with pytest.raises(ValueError,match='present and unique'):
        validate_registry(duplicate)
