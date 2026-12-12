"""Run baseline/decomposed Agent arms from automatic decomposition results."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs,model_roles,role_environment,score
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v6 import check_proposal,exercise,select_catalog
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.paper_function_agent_v6 import run_agent


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def completed_cases(auto_results,indices=None):
    rows=[row for row in read(auto_results)['results'] if row.get('status')=='completed']
    if indices is not None:
        wanted=set(indices);rows=[row for row in rows if row['sequence'] in wanted]
    result=[]
    for row in rows:
        selected=row['selected']
        result.append({'sequence':row['sequence'],'function_id':selected['function_id'],
            'boundary':selected['boundary'],'helper':selected['helper'],
            'downstream':selected['downstream'],'probe':selected['probe'],
            'baseline_value':selected['baseline_value'],
            'decomposed_value':selected['decomposed_value']})
    return result


def equivalent(left,right):
    def value(item):
        return item[0] if isinstance(item,list) and len(item)==1 else item
    return value(left)==value(right)


def answer_equivalent(left,right):
    if left is None or right is None:return left is right
    def value(answer):
        item=answer.get('value')
        return item[0] if isinstance(item,list) and len(item)==1 else item
    return value(left)==value(right)


def run(output,graph_root,source_train,auto_results,indices=None):
    output.mkdir(parents=True,exist_ok=False)
    cases=completed_cases(auto_results,indices)
    if not cases:raise ValueError('No completed automatic decomposition cases selected')
    sources,questions,gold,metric=load_inputs('train')
    prompt=(ROOT/'prompts/function_pipeline_hybridqa_v6/agent.md').read_text(encoding='utf-8')
    manifest={'version':'auto-decomposition-agent-v1',
        'created_at':datetime.now().astimezone().isoformat(),
        'auto_results':str(auto_results),'graph_root':str(graph_root),
        'source_train':str(source_train),'indices':[case['sequence'] for case in cases],
        'gold_sent_to_agent':False,'model_roles':model_roles(),
        'scope':'same hardened graph; baseline target function vs selected helper/downstream pair'}
    save(output/'manifest.json',manifest)
    client=ModelClient(role_environment('main'));rows=[]
    try:
        for case in cases:
            n=case['sequence'];question=questions[n-1];folder=output/f'{n:03d}';folder.mkdir()
            graph=read(graph_root/f'{n:03d}/graph.json')
            schema=read(source_train/f'questions/{n:03d}/schema_adopted.json')
            library=read(source_train/f'questions/{n:03d}/functions_adopted.json')
            target=next(fn for fn in library if fn['id']==case['function_id'])
            probe=case['probe']
            material={}
            for previous in questions[:n]:material.update(s.source_material(sources[previous['context_id']]))
            try:
                baseline=run_function(target,probe,schema,graph)
                helper_names={p['name'] for p in case['helper']['parameters']}
                helper_args={key:value for key,value in probe.items() if key in helper_names}
                records=run_function(case['helper'],helper_args,schema,graph)
                downstream_names={p['name'] for p in case['downstream']['parameters']}-{'input_records'}
                downstream_args={'input_records':records['value'],
                    **{key:value for key,value in probe.items() if key in downstream_names}}
                decomposed=run_function(case['downstream'],downstream_args,schema,graph)
                proposal={'upsert':[case['helper'],case['downstream']],'remove_ids':[],
                    'rationale':'automatic records-boundary decomposition',
                    'tests':[
                        {'function_id':case['helper']['id'],'arguments':helper_args,
                         'purpose':'records boundary','answers_question':False,'expectation':'nonempty'},
                        {'function_id':case['downstream']['id'],'arguments':downstream_args,
                         'purpose':'downstream equivalence','answers_question':True,'expectation':'nonempty'}]}
                checked=check_proposal([],proposal,schema,material)
                function_tests=exercise(client,question['question'],schema,graph,
                    [case['helper'],case['downstream']],checked['tests'],folder/'cache')
                available,catalog=select_catalog([],checked,
                    [case['helper'],case['downstream']],function_tests,schema,material)
                save(folder/'function_tests.json',function_tests)
                save(folder/'catalog_validation.json',catalog)
                if {fn['id'] for fn in available}!={case['helper']['id'],case['downstream']['id']}:
                    raise ValueError('Decomposed functions were not both admitted: '+
                                     repr(catalog.get('accepted_upsert_ids')))
                baseline_trace=run_agent(client,prompt,question['question'],schema,graph,
                    folder/'cache',functions=[target])
                decomposed_trace=run_agent(client,prompt,question['question'],schema,graph,
                    folder/'cache',functions=[case['helper'],case['downstream']])
                baseline_metrics=score(baseline_trace,gold[question['id']],metric)
                decomposed_metrics=score(decomposed_trace,gold[question['id']],metric)
                row={'sequence':n,'question_id':question['id'],'status':'completed',
                    'function_id':case['function_id'],
                    'boundary':case['boundary'],'probe':probe,
                    'baseline_value':baseline['value'],'decomposed_value':decomposed['value'],
                    'function_equivalent':equivalent(baseline['value'],decomposed['value']),
                    'helper_record_count':len(records['value']),
                    'accepted_upsert_ids':catalog['accepted_upsert_ids'],
                    'baseline_agent':{'answer':baseline_trace.get('answer'),
                        'metrics':baseline_metrics,
                        'answer_functions':baseline_trace.get('answer_functions',[])},
                    'decomposed_agent':{'answer':decomposed_trace.get('answer'),
                        'metrics':decomposed_metrics,
                        'answer_functions':decomposed_trace.get('answer_functions',[])}}
                row['agent_answer_equal']=answer_equivalent(
                    row['baseline_agent']['answer'],row['decomposed_agent']['answer'])
                save(folder/'proposal.json',proposal)
                save(folder/'baseline_agent_trace.json',baseline_trace)
                save(folder/'decomposed_agent_trace.json',decomposed_trace)
                print(f"DONE {n} function_eq={row['function_equivalent']} "
                      f"agent_eq={row['agent_answer_equal']}",flush=True)
            except Exception as exc:
                row={'sequence':n,'question_id':question['id'],'status':'failed',
                    'function_id':case['function_id'],
                    'boundary':case['boundary'],'error_type':type(exc).__name__,
                    'error':str(exc)[:2000]}
                print(f"FAILED {n} {type(exc).__name__}",flush=True)
            save(folder/'result.json',row);rows.append(row)
    finally:client.close()
    completed=[row for row in rows if row['status']=='completed']
    metrics={'selected':len(rows),'completed':len(completed),
        'function_equivalent':sum(row['function_equivalent'] for row in completed),
        'agent_answer_equal':sum(row['agent_answer_equal'] for row in completed),
        'baseline_em':sum(row['baseline_agent']['metrics']['em'] for row in completed)/len(completed) if completed else None,
        'decomposed_em':sum(row['decomposed_agent']['metrics']['em'] for row in completed)/len(completed) if completed else None,
        'baseline_f1':sum(row['baseline_agent']['metrics']['f1'] for row in completed)/len(completed) if completed else None,
        'decomposed_f1':sum(row['decomposed_agent']['metrics']['f1'] for row in completed)/len(completed) if completed else None}
    save(output/'results.json',{'metrics':metrics,'results':rows})
    lines=['# 自动分解 Agent 双臂实验','',f"样本：{len(rows)}；Gold 只用于评分。",'',
        f"- 完成：{metrics['completed']}/{metrics['selected']}",
        f"- 函数级等价：{metrics['function_equivalent']}/{metrics['completed']}",
        f"- Agent 答案一致：{metrics['agent_answer_equal']}/{metrics['completed']}",
        f"- baseline EM/F1：{metrics['baseline_em']:.4f}/{metrics['baseline_f1']:.4f}" if completed else '- baseline EM/F1：n/a',
        f"- decomposed EM/F1：{metrics['decomposed_em']:.4f}/{metrics['decomposed_f1']:.4f}" if completed else '- decomposed EM/F1：n/a',
        '','| 题 | 状态 | 函数 | baseline answer | decomposed answer |','|---:|---|---|---|---|']
    for row in rows:
        if row['status']=='completed':
            lines.append(f"| {row['sequence']} | completed | {row['function_id']} | "
                f"{json.dumps(row['baseline_agent']['answer'],ensure_ascii=False)} | "
                f"{json.dumps(row['decomposed_agent']['answer'],ensure_ascii=False)} |")
        else:lines.append(f"| {row['sequence']} | failed | {row['function_id']} | - | - |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--auto-results',type=Path,required=True)
    parser.add_argument('--indices',type=int,nargs='*')
    args=parser.parse_args()
    run(args.output,args.graph_root,args.source_train,args.auto_results,args.indices)


if __name__=='__main__':main()
