"""Summarize automatic decomposition Agent results with explicit ambiguity controls."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from fibo_hybridqa.metric_scope_v6 import select_rows


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def summary(rows,excluded):
    selected=[row for row in rows if row.get('status')=='completed' and row['sequence'] not in excluded]
    count=len(selected)
    baseline_em=sum(row['baseline_agent']['metrics']['em'] for row in selected)/count if count else None
    decomposed_em=sum(row['decomposed_agent']['metrics']['em'] for row in selected)/count if count else None
    baseline_f1=sum(row['baseline_agent']['metrics']['f1'] for row in selected)/count if count else None
    decomposed_f1=sum(row['decomposed_agent']['metrics']['f1'] for row in selected)/count if count else None
    return {'questions':count,'baseline_em':baseline_em,'decomposed_em':decomposed_em,
        'baseline_f1':baseline_f1,'decomposed_f1':decomposed_f1,
        'function_equivalent':sum(row['function_equivalent'] for row in selected),
        'agent_answer_equal':sum(row['agent_answer_equal'] for row in selected),
        'baseline_function_calls':sum(len(row['baseline_agent'].get('answer_functions',[])) for row in selected),
        'decomposed_function_calls':sum(len(row['decomposed_agent'].get('answer_functions',[])) for row in selected)}


def trace_summary(root,rows):
    baseline_events=decomposed_events=0
    for row in rows:
        if row.get('status')!='completed':continue
        folder=root/f'{row["sequence"]:03d}'
        baseline_events+=len(read(folder/'baseline_agent_trace.json')['events'])
        decomposed_events+=len(read(folder/'decomposed_agent_trace.json')['events'])
    return {'baseline_events':baseline_events,'decomposed_events':decomposed_events}


def report(all_metrics,controlled_metrics,excluded,trace):
    def ratio(value):return 'n/a' if value is None else f'{value:.4f}'
    lines=['# 自动分解 Agent 结果分析','',f"歧义控制题：{sorted(excluded) or 'none'}",'',
        '| 口径 | 题数 | baseline EM/F1 | decomposed EM/F1 | 函数等价 | Agent一致 |',
        '|---|---:|---|---|---:|---:|',
        f"| 全部完成题 | {all_metrics['questions']} | {ratio(all_metrics['baseline_em'])}/"
        f"{ratio(all_metrics['baseline_f1'])} | {ratio(all_metrics['decomposed_em'])}/"
        f"{ratio(all_metrics['decomposed_f1'])} | {all_metrics['function_equivalent']} | "
        f"{all_metrics['agent_answer_equal']} |",
        f"| 排除歧义题 | {controlled_metrics['questions']} | {ratio(controlled_metrics['baseline_em'])}/"
        f"{ratio(controlled_metrics['baseline_f1'])} | {ratio(controlled_metrics['decomposed_em'])}/"
        f"{ratio(controlled_metrics['decomposed_f1'])} | {controlled_metrics['function_equivalent']} | "
        f"{controlled_metrics['agent_answer_equal']} |",
        '','## Agent 执行面','',
        f"- baseline 函数调用：{all_metrics['baseline_function_calls']}",
        f"- decomposed 函数调用：{all_metrics['decomposed_function_calls']}",
        f"- baseline Agent 事件：{trace['baseline_events']}",
        f"- decomposed Agent 事件：{trace['decomposed_events']}",
        '','拆分增加了显式调用和 trace 事件，因此没有证据表明运行时更快；其收益主要是缩小单个函数的逻辑面，',
        '并把中间 records 与下游投影分开记录。']
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--results',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--exclude',type=int,nargs='*',default=[])
    parser.add_argument('--scope',choices=('raw_all','optimization_eligible',
        'source_conflict_controlled'),default='raw_all')
    args=parser.parse_args()
    root=args.results.parent
    rows=read(args.results)['results'];excluded=set(args.exclude)
    if args.scope!='raw_all':
        scoped,scope=select_rows(rows,args.scope)
        archived_sequences={row['sequence'] for row in rows if row not in scoped}
        excluded|=archived_sequences
    all_metrics=summary(rows,set())
    controlled_metrics=summary(rows,excluded)
    trace=trace_summary(root,rows)
    args.output.mkdir(parents=True,exist_ok=False)
    value={'version':'auto-decomposition-agent-analysis-v1','excluded_questions':sorted(excluded),
        'all':all_metrics,'controlled':controlled_metrics,'trace':trace}
    (args.output/'analysis.json').write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (args.output/'report_zh.md').write_text(report(all_metrics,controlled_metrics,excluded,trace),encoding='utf-8')
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
