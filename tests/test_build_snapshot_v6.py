import json

import pytest

from fibo_hybridqa.build_snapshot_v6 import bind_manifest,compute_snapshot_id,verify_snapshot


def manifest():
    return {'version':'build-generalization-batch-v1','source_train':'train','indices':[1],
        'scope':'Units -> Build','question_or_gold_sent_to_build':False,
        'compose_agent_repair_judge_executed':False,
        'model_roles':{'main':{'model':'m','temperature':0}},
        'implementation_sha256':{'build':'a'},'archived_question_ids':[],'rows':[]}


def test_bind_manifest_adds_stable_snapshot_id():
    value=bind_manifest(manifest())
    assert value['snapshot_id']==compute_snapshot_id(value)
    changed={**value,'model_roles':{'main':{'model':'m','temperature':1}}}
    with pytest.raises(ValueError,match='does not match'):
        bind_manifest(changed)


def test_verify_snapshot_binds_manifest_and_graph_files(tmp_path):
    root=tmp_path/'batch';folder=root/'001';folder.mkdir(parents=True)
    value=bind_manifest(manifest())
    (root/'batch_manifest.json').write_text(json.dumps(value),encoding='utf-8')
    (folder/'graph.json').write_text('{"entities":[]}',encoding='utf-8')
    record=verify_snapshot(root,value['snapshot_id'],write_binding=True)
    assert record['manifest_id_valid']
    assert record['file_hashes']['001/graph.json']
    assert (root/'snapshot_binding.json').exists()
