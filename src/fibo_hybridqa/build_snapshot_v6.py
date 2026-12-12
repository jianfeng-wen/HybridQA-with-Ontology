"""Stable IDs and verification for protocol-bound Build snapshots."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path


SNAPSHOT_FIELDS=('version','source_train','indices','scope','question_or_gold_sent_to_build',
    'compose_agent_repair_judge_executed','model_roles','implementation_sha256',
    'archived_question_ids','rows')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def compute_snapshot_id(manifest):
    payload={field:manifest.get(field) for field in SNAPSHOT_FIELDS}
    return 'BS_'+digest(payload)[:32]


def bind_manifest(manifest):
    value=deepcopy(manifest)
    expected=compute_snapshot_id(value)
    current=value.get('snapshot_id')
    if current and current!=expected:
        raise ValueError('Build snapshot ID does not match manifest contents')
    value['snapshot_id']=expected
    return value


def verify_snapshot(root,expected_id=None,write_binding=False):
    root=Path(root);manifest=read(root/'batch_manifest.json')
    snapshot_id=compute_snapshot_id(manifest)
    bound=manifest.get('snapshot_id')
    if bound and bound!=snapshot_id:
        raise ValueError('Stored Build snapshot ID mismatch')
    if expected_id and expected_id!=snapshot_id:
        raise ValueError('Unexpected Build snapshot ID: expected '+expected_id+', got '+snapshot_id)
    files={}
    for graph in sorted(root.glob('[0-9][0-9][0-9]/graph.json')):
        relative=graph.relative_to(root).as_posix()
        files[relative]=file_digest(graph)
    results_path=root/'results.json'
    if results_path.exists():files['results.json']=file_digest(results_path)
    record={'version':'build-snapshot-binding-v1','source_output':str(root),
        'snapshot_id':snapshot_id,'manifest_stored_id':bound,
        'manifest_id_valid':bound is None or bound==snapshot_id,
        'manifest_sha256':file_digest(root/'batch_manifest.json'),
        'file_hashes':files}
    if write_binding:
        (root/'snapshot_binding.json').write_text(
            json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return record
