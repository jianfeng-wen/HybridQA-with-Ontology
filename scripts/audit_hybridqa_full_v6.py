"""Read-only verification of finished 35/35/15 artifacts and official scores."""
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from experiment_data_hybridqa_v1 import ROOT,PREPARED,read,load_inputs,score,sha
import run_hybridqa_function_v6 as driver


def run():
    root=ROOT/'outputs/hybridqa_football_35_15_v6';protocol=driver.inference_protocol()
    expected=read(root/'frozen/manifest.json')
    assert expected['implementation']==protocol
    for directory in ['train_replay','test']:
        manifest=read(root/directory/'manifest.json')
        assert all(manifest[k]==v for k,v in protocol.items())
        assert manifest['runner_sha256']==sha(ROOT/'scripts/run_hybridqa_frozen_v6.py')
        assert manifest['schema_sha256']==s.digest(read(root/'frozen/schema.json'))
        assert manifest['functions_sha256']==s.digest(read(root/'frozen/functions.json'))
        assert not manifest['test_time_updates']
    for final,frozen in [('schema_final.json','schema.json'),('schema_final.owl','schema.owl'),('functions_final.json','functions.json')]:
        assert sha(root/'train'/final)==sha(root/'frozen'/frozen)
    recomputed=0
    for split in ['train','test']:
        sources,questions,gold,metric=load_inputs(split)
        for n,q in enumerate(questions,1):
            if split=='train':
                result=read(root/'train/questions'/f'{n:03d}'/'result.json')
                metrics=[result['initial'],result['final']]
                metrics.append(read(root/'train_replay/questions'/f'{n:03d}'/'result.json')['metrics'])
            else:metrics=[read(root/'test/questions'/f'{n:03d}'/'result.json')['metrics']]
            for recorded in metrics:
                assert score({'answer':recorded['answer'],'abstained':recorded['abstained']},gold[q['id']],metric)==recorded
                recomputed+=1
        for name in ['questions.jsonl','sources.jsonl','gold.jsonl','questions_zh.md']:
            assert sha(PREPARED/split/name)==sha(root/'prepared'/split/name)
    original=read(PREPARED/'selection_manifest.json')['raw_inputs_sha256']
    assert all(sha(Path(p))==digest for p,digest in original.items())
    for name in ['engineering_recovery.json','engineering_recovery_evidence.json']:
        assert all(sha(root/path)==digest for path,digest in read(root/name)['completed_checkpoints_sha256'].items())
    snapshot=root/'implementation_snapshot';changes=[]
    for p in snapshot.rglob('*'):
        if p.is_file() and sha(p)!=sha(ROOT/p.relative_to(snapshot)):
            changes.append(p.relative_to(snapshot).as_posix())
    assert set(changes)=={'scripts/run_hybridqa_function_v6.py','src/fibo_hybridqa/requirements_v6.py'}
    for kind,count in [('train_online',35),('train_final',35),('test_final',15)]:
        bundle=read(root/'graphs'/(kind+'.json'));assert len(bundle['graphs'])==count
        assert len(list((root/'cypher'/kind).glob('q*.cypher')))==count
        assert (root/'cypher'/kind/'all_graphs.cypher').stat().st_size>0
    for directory,count in [('train',35),('train_replay',35),('test',15)]:
        summary=read(root/directory/'summary.json')
        assert summary['status']=='completed' and summary['completed']==count
        audit=read(root/directory/('online_artifact_audit.json' if directory=='train' else 'audit.json'))
        assert audit['audit_status']=='passed'
    assert read(root/'frozen/logical_validation.json')['status']=='passed'
    assert read(root/'runtime_review.json')['status']=='reviewed'
    assert read(root/'freeze_readiness.json')['status']=='ready'
    result={'status':'passed','official_scores_recomputed':recomputed,'raw_files_verified':len(original),
        'raw_inputs_unchanged':True,'prepared_copies_identical':True,'prior_checkpoints_unchanged':True,
        'frozen_schema_functions_unchanged':True,'replay_test_same_implementation':True,
        'graph_counts':{'train_online':35,'train_final':35,'test_final':15},
        'recorded_training_engineering_changes':changes,'logical_validation':'passed',
        'meaning':'Artifact integrity and recorded protocol verified; does not assert semantic correctness or generalization'}
    s.save(root/'artifact_validation.json',result);print(result)


if __name__=='__main__':run()
