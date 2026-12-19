"""Train reusable S/F, then freeze and evaluate predeclared disjoint corpora."""
import argparse
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.hybridqa_data import page_key
from experiment_data_hybridqa_v1 import load_inputs,read
from round_history_audit_v1 import RoundAudit
import run_hybridqa_function_v6 as train
import evaluate_schema_generalization_v6 as frozen


def run(output,train_indices,holdout_indices,split='train',repairs=3,
        allow_engineering_update=False,requirements_batch_size=0,*,batch_size=7,legacy_sequential=False):
    sources,questions,_,_=load_inputs('train')
    eval_sources,eval_questions,_,_=load_inputs(split)
    for indices,pool in ((train_indices,questions),(holdout_indices,eval_questions)):
        if not indices or len(indices)!=len(set(indices)) or any(n<1 or n>len(pool) for n in indices):
            raise ValueError('Declare distinct valid train/holdout indices')
    train_pages={page_key(sources[questions[n-1]['context_id']]['table']) for n in train_indices}
    eval_pages={page_key(eval_sources[eval_questions[n-1]['context_id']]['table']) for n in holdout_indices}
    if train_pages & eval_pages or (split=='train' and set(train_indices)&set(holdout_indices)):
        raise ValueError('Training and holdout questions/corpora must be disjoint before any API work')
    plan={'train_indices':train_indices,'holdout_indices':holdout_indices,'holdout_split':split,
          'repair_budget':repairs,'protocol':train.inference_protocol(),
          'policy':'training Judge sees gold; Build source+S only; heldout kernel frozen'}
    if legacy_sequential:
        plan.update(train.domain_protocol(train_indices,requirements_batch_size))
    else:
        import run_batch_hybridqa_v6 as batch
        plan.update(mode='batch_v6',batch_size=requirements_batch_size or batch_size,
                    batch_protocol=batch.protocol())
    if (output/'plan.json').exists() and read(output/'plan.json')!=plan:
        old=read(output/'plan.json')
        old_settings={k:v for k,v in old.items() if k!='protocol'}
        new_settings={k:v for k,v in plan.items() if k!='protocol'}
        if not allow_engineering_update or old_settings!=new_settings:
            raise ValueError('Experiment plan changed; choose a new directory')
        s.save(output/'plan_revisions'/(s.digest(old)+'.json'),old)
    s.save(output/'plan.json',plan)
    if legacy_sequential:
        train.train(output/'train',train_indices,max_joint_repairs=repairs,
                    round_observer=RoundAudit(output/'train'),
                    requirements_batch_size=requirements_batch_size,
                    allow_engineering_update=allow_engineering_update)
    else:
        batch.train(output/'train',train_indices,requirements_batch_size or batch_size,repairs)
    frozen.run(output/'train',output/'holdout',split,holdout_indices)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--train-indices',type=int,nargs='+',required=True)
    p.add_argument('--holdout-indices',type=int,nargs='+',required=True)
    p.add_argument('--holdout-split',choices=['train','test'],default='train')
    p.add_argument('--repair-budget',type=int,choices=range(1,6),default=3)
    p.add_argument('--requirements-batch-size',type=int,choices=range(8),default=0)
    p.add_argument('--batch-size',type=int,default=7)
    p.add_argument('--legacy-sequential',action='store_true')
    p.add_argument('--resume-engineering-fix',action='store_true');a=p.parse_args()
    run(a.output,a.train_indices,a.holdout_indices,a.holdout_split,a.repair_budget,
        a.resume_engineering_fix,a.requirements_batch_size,batch_size=a.batch_size,
        legacy_sequential=a.legacy_sequential)
