"""Freeze a newly trained kernel; rebuild on repair-disjoint questions/corpora."""
import argparse
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.hybridqa_data import page_key
from experiment_data_hybridqa_v1 import load_inputs, read, score, sha
from run_hybridqa_frozen_v6 import answer_one
import run_hybridqa_function_v6 as driver


def select_holdout(training, split, indices):
    manifest=read(training/'manifest.json')
    if manifest.get('build_policy')!='schema_source_only_v2':
        raise ValueError('Retrain with source-only Build before this evaluation; do not reuse an older repair policy as a new experiment')
    summary=read(training/'summary.json')
    if summary['status']!='completed':raise ValueError('Training must be complete')
    train_sources,train_questions,_,_=load_inputs('train')
    used=set(manifest['indices'])
    initial=training.parent/'initial_state.json'
    if initial.exists():used.update(read(initial)['completed_indices'])
    pages={page_key(train_sources[train_questions[n-1]['context_id']]['table']) for n in used}
    sources,questions,gold,metric=load_inputs(split)
    if not indices or len(set(indices))!=len(indices):raise ValueError('Select distinct holdout indices before running')
    for n in indices:
        if not 1<=n<=len(questions):raise ValueError('Holdout index out of range')
        if split=='train' and n in used:raise ValueError('Holdout question participated in repair')
        if page_key(sources[questions[n-1]['context_id']]['table']) in pages:
            raise ValueError('Holdout corpus overlaps a training/repair page')
    return sources,questions,gold,metric,sorted(used)


def run(training,output,split,indices):
    training=training.resolve();output=output.resolve()
    if training==output or training in output.parents or output in training.parents:
        raise ValueError('Frozen evaluation must use a separate sibling output directory')
    sources,questions,gold,metric,used=select_holdout(training,split,indices)
    if read(training/'summary.json').get('mode')=='batch_v6':
        from run_batch_hybridqa_v6 import frozen
        return frozen(training,output,split,indices)
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    status = read(training/'summary.json')
    manifest={**driver.release_metadata(training, status, schema, functions),
        'policy':'frozen_new_question_new_corpus_source_only_v1','split':split,'indices':indices,
        'training_indices':used,'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),
        'training_manifest_sha256':sha(training/'manifest.json'),'training_output':str(training.resolve()),
        'implementation':driver.inference_protocol(),'runner_sha256':sha(Path(__file__)),'judge_enabled':False,'repair_enabled':False,
        'gold_in_worker':False,'scope':'Disjoint from this training/repair run; not a claim of globally unseen benchmark data'}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:
        raise ValueError('Evaluation protocol changed; use a new directory')
    s.save(output/'manifest.json',manifest)
    s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    rows=[]
    for n in indices:
        q=questions[n-1];checkpoint=output/'questions'/f'{n:03d}'/'result.json'
        if checkpoint.exists():rows.append(read(checkpoint));continue
        trace=answer_one(n,q,sources[q['context_id']],schema,functions,driver.prompts(),output)
        result={'sequence':n,'question_id':q['id'],'context_id':q['context_id'],
                'metrics':score(trace,gold[q['id']],metric)}
        s.save(checkpoint,result);rows.append(result)
        s.save(output/'summary.json',{'status':'completed' if len(rows)==len(indices) else 'running',
            'completed':len(rows),'expected':len(indices),'em':sum(r['metrics']['em'] for r in rows)/len(rows),
            'f1':sum(r['metrics']['f1'] for r in rows)/len(rows),'results':rows})
    if s.digest(read(training/'schema_final.json'))!=manifest['schema_sha256'] or s.digest(read(training/'functions_final.json'))!=manifest['functions_sha256']:
        raise RuntimeError('Training kernel changed during frozen evaluation')
    s.save(output/'summary.json',{'status':'completed','completed':len(rows),'expected':len(indices),
        'em':sum(r['metrics']['em'] for r in rows)/len(rows),
        'f1':sum(r['metrics']['f1'] for r in rows)/len(rows),'results':rows})


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--training',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--split',choices=['train','test'],default='train')
    p.add_argument('--indices',type=int,nargs='+',required=True);a=p.parse_args()
    run(a.training,a.output,a.split,a.indices)
