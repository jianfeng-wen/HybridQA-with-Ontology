"""Run Agent + official scoring on frozen hardened Build graphs."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs,model_roles,role_environment,score
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent


def metrics(rows):
    completed=[row for row in rows if row['status']=='completed']
    return {'selected':len(rows),'completed':len(completed),
        'em':sum(row['metrics']['em'] for row in completed)/len(completed) if completed else None,
        'f1':sum(row['metrics']['f1'] for row in completed)/len(completed) if completed else None,
        'baseline_em':sum(row['baseline_metrics']['em'] for row in completed)/len(completed) if completed else None,
        'baseline_f1':sum(row['baseline_metrics']['f1'] for row in completed)/len(completed) if completed else None,
        'em_delta':sum(row['metrics']['em']-row['baseline_metrics']['em'] for row in completed)/len(completed) if completed else None,
        'f1_delta':sum(row['metrics']['f1']-row['baseline_metrics']['f1'] for row in completed)/len(completed) if completed else None}


def run(output,graph_root,source_train,indices):
    output.mkdir(parents=True,exist_ok=False)
    sources,questions,gold,metric=load_inputs('train')
    prompt=(ROOT/'prompts/function_pipeline_hybridqa_v6/agent.md').read_text(encoding='utf-8')
    save(output/'manifest.json',{'version':'hardened-build-agent-batch-v1',
        'created_at':datetime.now().astimezone().isoformat(),'indices':indices,
        'graph_root':str(graph_root),'source_train':str(source_train),
        'scope':'hardened Build -> Agent -> official scoring; no Compose/Repair/Judge',
        'gold_sent_to_agent':False,'functions_policy':'same final function catalog as historical source run',
        'model_roles':model_roles()})
    client=ModelClient(role_environment('main'));rows=[]
    try:
        for n in indices:
            question=questions[n-1];folder=output/f'{n:03d}';folder.mkdir()
            graph=json.loads((graph_root/f'{n:03d}/graph.json').read_text(encoding='utf-8'))
            schema=json.loads((source_train/f'questions/{n:03d}/schema_adopted.json').read_text(encoding='utf-8'))
            functions=json.loads((source_train/f'questions/{n:03d}/functions_adopted.json').read_text(encoding='utf-8'))
            baseline=json.loads((source_train/f'questions/{n:03d}/result.json').read_text(encoding='utf-8'))['final']
            print('AGENT '+str(n),flush=True)
            try:
                trace=run_agent(client,prompt,question['question'],schema,graph,folder/'cache',functions=functions)
                scored=score(trace,gold[question['id']],metric)
                save(folder/'agent_trace.json',trace);save(folder/'evaluation.json',scored)
                row={'sequence':n,'question_id':question['id'],'status':'completed',
                    'answer':trace.get('answer'),'abstained':trace.get('abstained'),
                    'metrics':scored,'baseline_metrics':baseline,
                    'answer_functions':trace.get('answer_functions',[]),
                    'events':len(trace.get('events',[]))}
            except Exception as exc:
                row={'sequence':n,'question_id':question['id'],'status':'failed',
                    'error_type':type(exc).__name__,'error':str(exc)[:2400],
                    'baseline_metrics':baseline}
            save(folder/'summary.json',row);rows.append(row);print('DONE '+str(n)+' '+str(row['status']),flush=True)
    finally:client.close()
    summary=metrics(rows);save(output/'summary.json',{'metrics':summary,'results':rows})
    lines=['# 硬化 Build → Agent → 官方评分','',
        f"- 完成：{summary['completed']}/{summary['selected']}",
        f"- 当前 EM/F1：{summary['em']:.4f} / {summary['f1']:.4f}",
        f"- 历史同题 EM/F1：{summary['baseline_em']:.4f} / {summary['baseline_f1']:.4f}",
        f"- Delta EM/F1：{summary['em_delta']:+.4f} / {summary['f1_delta']:+.4f}",'',
        '| 序号 | 状态 | 当前EM | 当前F1 | 历史EM | 历史F1 | 事件 |','|---:|---|---:|---:|---:|---:|---:|']
    for row in rows:
        if row['status']=='completed':
            lines.append(f"| {row['sequence']} | completed | {row['metrics']['em']:.4f} | {row['metrics']['f1']:.4f} | "
                f"{row['baseline_metrics']['em']:.4f} | {row['baseline_metrics']['f1']:.4f} | {row['events']} |")
        else:lines.append(f"| {row['sequence']} | failed | - | - | - | - | - |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--indices',type=int,nargs='+',required=True)
    args=parser.parse_args();run(args.output,args.graph_root,args.source_train,args.indices)


if __name__=='__main__':
    main()
