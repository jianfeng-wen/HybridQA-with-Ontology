"""Freeze the hardened Build baseline and its Agent measurement controls."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from fibo_hybridqa.metric_scope_v6 import load_policy


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def file_hashes(root,prefix):
    root=Path(root);result={}
    paths=[root/'results.json']
    paths.extend(sorted(root.glob('[0-9][0-9][0-9]/graph.json')))
    paths.extend(sorted(root.glob('[0-9][0-9][0-9]/graph_quality.json')))
    paths.extend(sorted(root.glob('[0-9][0-9][0-9]/summary.json')))
    for path in paths:
        if path.exists():result[prefix+'/'+path.relative_to(root).as_posix()]=digest(path)
    return result


def implementation_hashes():
    paths=[
        'src/fibo_hybridqa/build_snapshot_v6.py',
        'src/fibo_hybridqa/graph_identity_v6.py',
        'src/fibo_hybridqa/graph_quality_v6.py',
        'src/fibo_hybridqa/source_units_hybridqa_v6.py',
        'src/fibo_hybridqa/metric_scope_v6.py',
        'src/fibo_hybridqa/question_archive_v6.py',
        'src/fibo_hybridqa/paper_function_agent_v6.py',
        'scripts/run_build_generalization_batch_v1.py',
        'scripts/replay_build_quality_from_cache_v1.py',
        'scripts/run_auto_decomposition_search_v1.py',
        'scripts/run_auto_decomposition_agent_v1.py',
        'scripts/run_decomposition_fault_injection_v1.py',
        'configs/question_archive_v1.json',
        'configs/metric_evaluation_policy_v1.json',
        'prompts/function_pipeline_hybridqa_v6/build.md',
        'prompts/function_pipeline_hybridqa_v6/agent.md',
    ]
    return {path:digest(ROOT/path) for path in paths}


def run(source_a,source_b,replay_a,replay_b,agent_results,analysis,
        fault_injection,ambiguity_smoke,output):
    source_a=Path(source_a);source_b=Path(source_b)
    replay_a=Path(replay_a);replay_b=Path(replay_b)
    agent_results=Path(agent_results);analysis=Path(analysis)
    fault_injection=Path(fault_injection);ambiguity_smoke=Path(ambiguity_smoke)
    a_metrics=read(replay_a/'results.json')['metrics']
    b_metrics=read(replay_b/'results.json')['metrics']
    agent=read(analysis/'analysis.json')
    policy=load_policy()
    bindings={}
    for name,root in (('a',source_a),('b',source_b)):
        path=root/'snapshot_binding.json'
        if not path.exists():raise ValueError('Missing Build snapshot binding: '+str(path))
        bindings[name]=read(path)
    hashes={**file_hashes(replay_a,'build_a'),**file_hashes(replay_b,'build_b'),
        **file_hashes(agent_results,'agent')}
    manifest={'version':'build-p0-frozen-v3','status':'frozen',
        'primary_build':'build_a','replication_control':'build_b',
        'source_builds':{'a':str(source_a),'b':str(source_b)},
        'hardened_replays':{'a':str(replay_a),'b':str(replay_b)},
        'build_snapshot_ids':{name:value['snapshot_id'] for name,value in bindings.items()},
        'agent_results':str(agent_results),'agent_analysis':str(analysis),
        'indices':[],
        'build_metrics':{'a':a_metrics,'b':b_metrics},
        'agent_metrics':{'all':agent['all'],'source_conflict_controlled':agent['controlled'],
            'trace':agent['trace'],'excluded_questions':agent['excluded_questions']},
        'engineering_metrics':read(fault_injection/'faults.json')['metrics'],
        'ambiguity_policy_smoke':read(ambiguity_smoke/'results.json')['metrics'],
        'fault_injection_results':str(fault_injection),
        'ambiguity_policy_smoke_results':str(ambiguity_smoke),
        'metric_policy':policy,'file_hashes':hashes,
        'implementation_sha256':implementation_hashes(),
        'known_sources_of_variance':[
            'Same request keys produced different complete Graph JSON responses in 18/18 A/B questions.',
            'The frozen baseline binds these exact Build responses and the current deterministic hardening postprocessor.',
            'The frozen baseline does not claim deterministic Build content reproduction.'
        ]}
    # The source manifests are the authoritative index list.
    manifest['indices']=read(source_a/'batch_manifest.json')['indices']
    output.mkdir(parents=True,exist_ok=False)
    (output/'baseline_manifest.json').write_text(
        json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    lines=['# Build P0 v3 冻结','',
        f"- 主 Build：`{replay_a}`",
        f"- 重复控制：`{replay_b}`",
        f"- 协议快照 ID：`{manifest['build_snapshot_ids']['a']}`",
        f"- A critical：{a_metrics['critical_question_count']}/{a_metrics['selected']}",
        f"- B critical：{b_metrics['critical_question_count']}/{b_metrics['selected']}",
        f"- Q3 源冲突控制后 Agent 题数：{agent['controlled']['questions']}",
        f"- 受控 baseline/decomposed EM：{agent['controlled']['baseline_em']:.4f}/"
        f"{agent['controlled']['decomposed_em']:.4f}",
        f"- 受控 baseline/decomposed F1：{agent['controlled']['baseline_f1']:.4f}/"
        f"{agent['controlled']['decomposed_f1']:.4f}",
        f"- 故障搜索空间下降：{manifest['engineering_metrics']['avg_search_space_reduction']:.2%}",
        f"- 首次定位步骤下降：{manifest['engineering_metrics']['avg_localization_step_reduction']:.2%}",
        f"- Q3 歧义策略两臂答案一致：{manifest['ambiguity_policy_smoke']['agent_answer_equal']}/"
        f"{manifest['ambiguity_policy_smoke']['completed']}",
        '', '该基线绑定具体 Build 响应，不宣称 Build 内容可确定性复现。']
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({'version':manifest['version'],
        'snapshot_id':manifest['build_snapshot_ids']['a'],
        'a_critical':a_metrics['critical_question_count'],
        'b_critical':b_metrics['critical_question_count'],
        'controlled_metrics':agent['controlled']},ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source-a',type=Path,required=True)
    parser.add_argument('--source-b',type=Path,required=True)
    parser.add_argument('--replay-a',type=Path,required=True)
    parser.add_argument('--replay-b',type=Path,required=True)
    parser.add_argument('--agent-results',type=Path,required=True)
    parser.add_argument('--analysis',type=Path,required=True)
    parser.add_argument('--fault-injection',type=Path,required=True)
    parser.add_argument('--ambiguity-smoke',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    run(args.source_a,args.source_b,args.replay_a,args.replay_b,
        args.agent_results,args.analysis,args.fault_injection,
        args.ambiguity_smoke,args.output)


if __name__=='__main__':main()
