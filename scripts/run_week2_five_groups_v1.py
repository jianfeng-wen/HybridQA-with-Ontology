"""Fresh 35/15 training and five-group comparison, with immutable round history."""
import argparse
from pathlib import Path
import shutil
import time
from fibo_hybridqa import sequential_schema_v4 as s
from experiment_data_hybridqa_v1 import ROOT,PREPARED,load_inputs,read,sha,model_roles,role_environment,score
from round_history_audit_v1 import RoundAudit
import run_hybridqa_function_v6 as train_driver
import run_hybridqa_frozen_v6 as frozen_driver
import review_hybridqa_runtime_v6 as review
import freeze_hybridqa_v6 as freeze
import replay_saved_train_graphs_v1 as saved
import finalize_hybridqa_experiment_v6 as finalize

DEFAULT=ROOT/'outputs/hybridqa_week2_exp2_35_15_v2_output64k'


def protocol():
    paths=[p for folder in ('src','prompts') for p in (ROOT/folder).rglob('*') if p.is_file() and p.suffix in ('.py','.md','.json')]
    paths += [Path(__file__),ROOT/'scripts/round_history_audit_v1.py',ROOT/'scripts/run_hybridqa_function_v6.py',
        ROOT/'scripts/run_hybridqa_frozen_v6.py',ROOT/'scripts/replay_saved_train_graphs_v1.py',ROOT/'scripts/freeze_hybridqa_v6.py',
        ROOT/'scripts/review_hybridqa_runtime_v6.py',ROOT/'scripts/finalize_hybridqa_experiment_v6.py',ROOT/'scripts/experiment_data_hybridqa_v1.py']
    return {str(p.relative_to(ROOT)):sha(p) for p in paths}


def prepare(root):
    root.mkdir(parents=True,exist_ok=True);files=protocol()
    manifest={'experiment':'week2-exp2-five-groups-output64k','train_questions':35,'test_questions':15,
        'truncation_policy':'stop_unscored_on_output_limit; never replace truncation with an empty graph',
        'initial_S_F':'empty','fibo_enabled':False,'data_cube_enabled':False,'max_joint_repairs_per_round':1,
        'groups':['online_before_repair','online_after_adoption','frozen_rebuild_train','frozen_saved_train_graph','frozen_test'],
        'model_roles':model_roles(),'prepared_manifest_sha256':sha(PREPARED/'selection_manifest.json'),
        'implementation_sha256':files,'workers':1,'round_audit_version':RoundAudit.version,
        'saved_graph_policy':'Byte-identical saved graph input; declared axiom closure may be applied in memory by the same frozen executor in both replay groups',
        'test_scope':'Same previously evaluated dev15; comparative experiment, not a new untouched test set',
        'git_commit':None,'git_metadata_policy':'not queried; no Git commands during this run'}
    p=root/'manifest.json'
    if p.exists() and read(p)!=manifest:raise ValueError('Experiment protocol changed; use a new output root')
    s.save(p,manifest)
    for relative in files:
        target=root/'implementation_snapshot'/relative
        if target.exists() and sha(target)!=files[relative]:raise ValueError('Snapshot differs: '+relative)
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/relative,target)
    for source in PREPARED.rglob('*'):
        if source.is_file():
            target=root/'prepared'/source.relative_to(PREPARED);target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists() and sha(target)!=sha(source):raise ValueError('Prepared copy differs')
            shutil.copy2(source,target)
    for split in ('train','test'):
        _,qs,_,_=load_inputs(split)
        assert len(qs)==(35 if split=='train' else 15)
    raw=read(PREPARED/'selection_manifest.json')['raw_inputs_sha256']
    assert all(sha(Path(p))==h for p,h in raw.items())
    return manifest


def report(root):
    _,train_q,gold,metric=load_inputs('train');_,test_q,test_gold,test_metric=load_inputs('test')
    groups={};details=[];recomputed=0
    for n,q in enumerate(train_q,1):
        online=read(root/'train/questions'/f'{n:03d}'/'result.json')
        rebuilt=read(root/'train_replay/questions'/f'{n:03d}'/'result.json')['metrics']
        reused=read(root/'saved_train_replay/questions'/f'{n:03d}'/'result.json')['metrics']
        values={'online_before_repair':online['initial'],'online_after_adoption':online['final'],
                'frozen_rebuild_train':rebuilt,'frozen_saved_train_graph':reused}
        for name,m in values.items():
            assert score({'answer':m['answer'],'abstained':m['abstained']},gold[q['id']],metric)==m
            recomputed+=1;groups.setdefault(name,[]).append(m)
        details.append({'sequence':n,'question':q['question'],'gold':gold[q['id']],'groups':values})
    for n,q in enumerate(test_q,1):
        m=read(root/'test/questions'/f'{n:03d}'/'result.json')['metrics']
        assert score({'answer':m['answer'],'abstained':m['abstained']},test_gold[q['id']],test_metric)==m
        recomputed+=1;groups.setdefault('frozen_test',[]).append(m)
    metrics={k:{'questions':len(rows),'correct':sum(r['em']==1 for r in rows),
        'em':sum(r['em'] for r in rows)/len(rows),'f1':sum(r['f1'] for r in rows)/len(rows)} for k,rows in groups.items()}
    audit=RoundAudit(root/'train');audit.verify()
    assert protocol()==read(root/'manifest.json')['implementation_sha256']
    raw=read(PREPARED/'selection_manifest.json')['raw_inputs_sha256'];assert all(sha(Path(p))==h for p,h in raw.items())
    summary={'groups':metrics,'round_history':read(root/'round_audit/summary.json'),
        'official_scores_recomputed':recomputed,'raw_files_unchanged':len(raw),
        'implementation_unchanged':True,'frozen_schema_sha256':s.digest(read(root/'frozen/schema.json')),
        'frozen_functions_sha256':s.digest(read(root/'frozen/functions.json'))}
    s.save(root/'five_group_summary.json',summary);s.save(root/'five_group_questions.json',details)
    labels=['在线修复前','在线采纳修复后','最终S/F重新构图回放','最终S/F复用训练原图回放','最终S/F测试15题']
    lines=['# 本周实验二：修复后 HybridQA 五组对照','',
        '沿用足球35训练/15评测划分，从空Schema和函数库开始；全部使用相同Go主模型配置，Judge使用Qwen。15题已在历史实验中使用，本次是同划分对照。',
        '','| 组别 | 题数 | 正确 | EM | F1 |','|---|---:|---:|---:|---:|']
    for label,(name,m) in zip(labels,metrics.items()):lines.append(f"| {label} | {m['questions']} | {m['correct']} | {m['em']*100:.2f}% | {m['f1']*100:.2f}% |")
    lines += ['', '旧轮次快照未改写。后续轮次对既有定义的更新，与修改历史文件分开统计；逐轮见 round_audit/NNN.json。',
        '原图复用组不调用构图模型，输入文件保持字节一致；相同执行器可以在内存中应用冻结S已经声明的公理闭包。',
        '',f"采纳修复改动早期定义的轮次：{summary['round_history']['rounds_repair_changed_earlier_definitions']}",
        '', '逐题分数与答案见 five_group_questions.json；Schema/F变更审计见 round_audit；最终S/F见 frozen；图与Cypher见 graphs/cypher。',
        '', '## 训练题逐题对照','','| 题号 | 修复前EM | 修复后EM | 重构回放EM | 原图回放EM |','|---|---:|---:|---:|---:|']
    for row in details:lines.append('| '+str(row['sequence'])+' | '+' | '.join(str(m['em']) for m in row['groups'].values())+' |')
    (root/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print('FIVE GROUPS',metrics,flush=True)


def run(root):
    prepare(root);audit=RoundAudit(root/'train')
    phases=[('train',lambda:train_driver.train(root/'train',list(range(1,36)),round_observer=audit)),
        ('runtime_review',lambda:review.run(root)),('freeze',lambda:freeze.run(root)),
        ('rebuild_train',lambda:frozen_driver.run('replay',root,1)),
        ('saved_graph_train',lambda:saved.run(root/'saved_train_replay',1,baseline=root)),
        ('test',lambda:frozen_driver.run('infer',root,1)),
        ('report',lambda:report(root)),('export_graphs',lambda:finalize.run(root))]
    state_path=root/'run_state.json';state=read(state_path) if state_path.exists() else {'completed_stages':[]}
    for name,work in phases:
        if name in state['completed_stages']:continue
        if protocol()!=read(root/'manifest.json')['implementation_sha256']:raise ValueError('Code changed during experiment')
        for attempt in range(1,4):
            state.update(status='running',stage=name,attempt=attempt);s.save(state_path,state)
            print('STAGE',name,'ATTEMPT',attempt,flush=True)
            try:
                work()
                expected={'train':('train/summary.json','completed',35),
                    'runtime_review':('runtime_review.json','reviewed',None),
                    'freeze':('freeze_readiness.json','ready',None),
                    'rebuild_train':('train_replay/summary.json','completed',35),
                    'saved_graph_train':('saved_train_replay/summary.json','completed',35),
                    'test':('test/summary.json','completed',15)}
                if name in expected:
                    file,status,count=expected[name];receipt=read(root/file)
                    if receipt['status']!=status or (count is not None and receipt['completed']!=count):
                        raise ValueError('Stage did not finish: '+name+'; inspect '+file)
                break
            except Exception as exc:
                message=str(exc)
                for role in ('main','judge'):message=message.replace(role_environment(role)['OPENAI_API_KEY'],'[REDACTED]')
                transport=type(exc).__name__ in ('APIConnectionError','APITimeoutError','ConnectError','ReadTimeout','ConnectTimeout')
                state.update(status='retrying' if transport and attempt<3 else 'stopped',error_type=type(exc).__name__,error=message[:3000]);s.save(state_path,state)
                print('STOP/RETRY',name,type(exc).__name__,message[:700],flush=True)
                if not transport or attempt==3:raise RuntimeError('Stage stopped; see run_state.json') from None
                time.sleep(15)
        state['completed_stages'].append(name);state.pop('error',None);state.pop('error_type',None);s.save(state_path,state)
    audit.verify();state.update(status='completed');s.save(state_path,state)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=DEFAULT);args=parser.parse_args()
    run(args.output)
