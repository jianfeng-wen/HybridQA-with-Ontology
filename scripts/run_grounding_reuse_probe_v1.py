"""Execute decomposed helpers and downstream tools on all compatible batch graphs."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa.grounding_reuse_v6 import run_reuse


def run(output,decomposition_pilot,graph_root,source_train,indices):
    output.mkdir(parents=True,exist_ok=False)
    _,questions,_,_=load_inputs('train');contexts={}
    for n in indices:
        schema=json.loads((source_train/f'questions/{n:03d}/schema_adopted.json').read_text(encoding='utf-8'))
        graph=json.loads((graph_root/f'{n:03d}/graph.json').read_text(encoding='utf-8'))
        contexts[questions[n-1]['id']]=(schema,graph)
    rows=[]
    for origin in (3,4,14,15):
        folder=decomposition_pilot/f'{origin:03d}'
        helper=json.loads((folder/'helper.json').read_text(encoding='utf-8'))
        downstream=json.loads((folder/'downstream.json').read_text(encoding='utf-8'))
        executions=run_reuse(helper,downstream,contexts)
        completed=[x for x in executions if x['status']=='completed']
        rows.append({'origin_sequence':origin,'helper_id':helper['id'],
            'downstream_id':downstream['id'],'compatible_context_count':len(executions),
            'nonempty_reuse_count':len(completed),
            'cross_question_reuse_count':sum(x['context_id']!=questions[origin-1]['id'] for x in completed),
            'downstream_reuse_count':len(completed),'executions':executions})
    metrics={'helper_count':len(rows),'helpers_with_cross_question_reuse':sum(
        row['cross_question_reuse_count']>0 for row in rows),
        'total_cross_question_nonempty_executions':sum(row['cross_question_reuse_count'] for row in rows),
        'total_downstream_nonempty_executions':sum(row['downstream_reuse_count'] for row in rows)}
    save(output/'reuse_results.json',{'metrics':metrics,'results':rows})
    lines=['# records helper 跨题复用','',f"- helper：{metrics['helper_count']}",
        f"- 有跨题非空复用的 helper：{metrics['helpers_with_cross_question_reuse']}/{metrics['helper_count']}",
        f"- 跨题非空执行：{metrics['total_cross_question_nonempty_executions']}",
        f"- downstream 非空执行：{metrics['total_downstream_nonempty_executions']}",'',
        '| 来源题 | helper | 兼容题数 | 非空复用 | 跨题复用 | downstream |','|---:|---|---:|---:|---:|---:|']
    for row in rows:lines.append(f"| {row['origin_sequence']} | {row['helper_id']} | "
        f"{row['compatible_context_count']} | {row['nonempty_reuse_count']} | "
        f"{row['cross_question_reuse_count']} | {row['downstream_reuse_count']} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--decomposition-pilot',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--indices',type=int,nargs='+',required=True)
    args=parser.parse_args();run(args.output,args.decomposition_pilot,args.graph_root,args.source_train,args.indices)


if __name__=='__main__':
    main()
