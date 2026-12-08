"""Replay frozen S/F on untouched per-round training graphs. Never builds graphs."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from copy import deepcopy
from pathlib import Path
import shutil
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.model_client_v4 import ModelClient
from experiment_data_hybridqa_v1 import ROOT,PREPARED,read,sha,load_inputs,score,role_environment,model_roles
import run_hybridqa_function_v6 as driver

BASELINE=ROOT/'outputs/hybridqa_football_35_15_v6'
OUTPUT=ROOT/'outputs/saved_train_graph_replay_35_go_v1'


def compatibility(graph,schema,material):
    known={k:{x['id'] for x in v} for k,v in schema.items()}
    result={'unknown_classes':sorted({e['class_id'] for e in graph['entities']}-known['classes']),
        'unknown_object_properties':sorted({f['predicate'] for f in graph['object_facts']}-known['object_properties']),
        'unknown_data_properties':sorted({f['predicate'] for f in graph['data_facts']}-known['data_properties']),
        'graph_modified':False,'blocks_agent':False}
    try:
        check_graph({k:graph.get(k,[]) for k in ['entities','object_facts','data_facts','issues']},schema,material)
        result.update(status='passed',validation_error=None)
    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
        result.update(status='issues',validation_error=str(exc)[:3000])
    return result


def answer_one(n,question,graph_path,schema,functions,prompt,output):
    graph=read(graph_path);schema=deepcopy(schema);functions=deepcopy(functions)
    if graph['context_id']!=question['context_id']:raise ValueError('Cross-question graph input')
    before=(s.digest(graph),s.digest(schema),s.digest(functions),sha(graph_path))
    client=ModelClient(role_environment('main'));folder=output/'questions'/f'{n:03d}'
    try:
        try:trace=driver.run_agent(client,prompt,question['question'],schema,graph,folder/'cache',functions=functions)
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            trace={'events':[],'answer':None,'abstained':True,'support':[],
                'reason':'saved_graph_execution_error','error_type':type(exc).__name__,'error':str(exc)[:2400]}
        s.save(folder/'agent_trace.json',trace)
        s.save(folder/'input_audit.json',{'question_id':question['id'],'context_id':question['context_id'],
            'graph_file_sha256':before[3],'graph_semantic_sha256':before[0],
            'graph_training_schema_sha256':graph['schema_sha256'],
            'agent_schema_sha256':before[1],'functions_sha256':before[2],
            'build_called':False,'graph_modified':False,'gold_passed_to_agent':False})
        return trace
    finally:
        client.close()
        if before!=(s.digest(graph),s.digest(schema),s.digest(functions),sha(graph_path)):
            raise RuntimeError('Immutable S/F/G changed during replay')


def prepare(output,workers,baseline=BASELINE):
    sources,questions,gold,metric=load_inputs('train');assert len(questions)==35
    old=read(baseline/'train_replay/manifest.json');current=driver.inference_protocol()
    changes=[k for k,v in old['code_sha256'].items() if current['code_sha256'].get(k)!=v]
    if set(changes)-{'src\\fibo_hybridqa\\model_client_v4.py'}:raise ValueError('Unexpected algorithm changes: '+repr(changes))
    if old['prompts']!=current['prompts']:raise ValueError('Historical inference prompts changed')
    schema=read(baseline/'frozen/schema.json');functions=read(baseline/'frozen/functions.json')
    frozen=read(baseline/'frozen/manifest.json')
    if s.digest(schema)!=frozen['schema_sha256'] or s.digest(functions)!=frozen['functions_sha256']:raise ValueError('Historical frozen S/F changed')
    inventory=[];guarded={}
    for p in [baseline/'frozen'/name for name in ['schema.json','schema.owl','functions.json']]:guarded[str(p)]=sha(p)
    for n,q in enumerate(questions,1):
        folder=baseline/'train/questions'/f'{n:03d}';p=folder/'graph_adopted.json';g=read(p)
        if g['context_id']!=q['context_id']:raise ValueError('Wrong graph context at '+str(n))
        old_schema=read(folder/'schema_adopted.json')
        if g['schema_sha256']!=s.digest(old_schema):raise ValueError('Training graph Schema digest mismatch')
        guarded[str(p)]=sha(p);guarded[str(folder/'schema_adopted.json')]=sha(folder/'schema_adopted.json')
        guarded[str(folder/'result.json')]=sha(folder/'result.json')
        inventory.append({'sequence':n,'question_id':q['id'],'context_id':q['context_id'],
            'source_graph':str(p),'source_graph_sha256':sha(p),'training_schema_sha256':g['schema_sha256'],
            'agent_schema_sha256':s.digest(schema),
            'compatibility':compatibility(g,schema,s.source_material(sources[q['context_id']]))})
    manifest={'experiment':'frozen S/F + per-round saved training G; no reconstruction',
        'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),
        'model_roles':model_roles(),'judge_called':False,'build_called':False,'repair_enabled':False,
        'graph_policy':'unchanged graph_adopted.json of the same question; incompatibility recorded, not repaired or vetoed',
        'parallel_workers':workers,'runner_sha256':sha(Path(__file__)),
        'selection_sha256':sha(PREPARED/'selection_manifest.json'),'implementation':current,
        'historical_code_changes':changes,'historical_model_roles':old['model_roles'],
        'comparison_limitation':'Go provider/model differs from historical DeepSeek run; no matched-model reconstructed-graph control requested',
        'guarded_source_files':guarded}
    output.mkdir(parents=True,exist_ok=True)
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Replay manifest changed')
    s.save(output/'manifest.json',manifest);s.save(output/'graph_inventory.json',inventory)
    for name,target in [('schema.json','schema_frozen.json'),('schema.owl','schema_frozen.owl'),('functions.json','functions_frozen.json')]:
        dst=output/target
        if dst.exists() and sha(dst)!=sha(baseline/'frozen'/name):raise ValueError('Frozen copy changed')
        shutil.copy2(baseline/'frozen'/name,dst)
    for row in inventory:
        dst=output/'questions'/f"{row['sequence']:03d}"/'graph.json';dst.parent.mkdir(parents=True,exist_ok=True)
        if dst.exists() and sha(dst)!=row['source_graph_sha256']:raise ValueError('Saved graph copy changed')
        shutil.copy2(row['source_graph'],dst)
        s.save(dst.parent/'compatibility.json',row['compatibility'])
    snap=output/'implementation_snapshot'
    for relative,digest in current['code_sha256'].items():
        dst=snap/relative;dst.parent.mkdir(parents=True,exist_ok=True)
        if dst.exists() and sha(dst)!=digest:raise ValueError('Snapshot changed')
        shutil.copy2(ROOT/relative,dst)
    shutil.copy2(Path(__file__),snap/Path(__file__).name)
    (snap/'agent.md').write_text(driver.prompts()['agent'],encoding='utf-8')
    return questions,gold,metric,schema,functions,inventory,manifest


def run(output,workers,baseline=BASELINE):
    questions,gold,metric,schema,functions,inventory,manifest=prepare(output,workers,baseline)
    results=[];todo=[];errors=[]
    for n,q in enumerate(questions,1):
        p=output/'questions'/f'{n:03d}'/'result.json'
        if p.exists():
            result=read(p)
            if result['question_id']!=q['id']:raise ValueError('Wrong cached question result')
            results.append(result)
        else:todo.append((n,q))
    def checkpoint():
        rows=sorted(results,key=lambda x:x['sequence']);count=len(rows)
        s.save(output/'summary.json',{'status':'completed' if count==35 else 'interrupted' if errors else 'running',
            'completed':count,'expected':35,'em':sum(r['metrics']['em'] for r in rows)/count if count else 0,
            'f1':sum(r['metrics']['f1'] for r in rows)/count if count else 0,'results':rows,'unscored_errors':errors,
            'build_called':False,'S_F_G_updated':False})
    checkpoint();pending={};iterator=iter(todo)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        def fill():
            while not errors and len(pending)<workers:
                item=next(iterator,None)
                if item is None:break
                n,q=item;path=output/'questions'/f'{n:03d}'/'graph.json'
                pending[pool.submit(answer_one,n,q,path,schema,functions,driver.prompts()['agent'],output)]=item
        fill()
        while pending:
            done,_=wait(pending,return_when=FIRST_COMPLETED)
            for future in done:
                n,q=pending.pop(future)
                try:trace=future.result()
                except Exception as exc:
                    key=role_environment('main')['OPENAI_API_KEY']
                    error={'sequence':n,'error_type':type(exc).__name__,'error':str(exc).replace(key,'[REDACTED]')[:2400],
                        'not_scored':True,'resume_policy':'keep completed checkpoints; retry unfinished question with its cache'}
                    s.save(output/'questions'/f'{n:03d}'/'unscored_error.json',error);errors.append(error)
                    print('UNSCORED_ERROR',n,error['error_type'],flush=True);checkpoint();continue
                result={'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
                    'metrics':score(trace,gold[q['id']],metric),'graph_sha256':inventory[n-1]['source_graph_sha256'],
                    'compatibility_status':inventory[n-1]['compatibility']['status']}
                s.save(output/'questions'/f'{n:03d}'/'result.json',result);results.append(result);checkpoint()
                print('SAVED_GRAPH',n,'completed',len(results),'/35','EM',result['metrics']['em'],'F1',result['metrics']['f1'],flush=True)
            fill()
    if any(sha(Path(p))!=digest for p,digest in manifest['guarded_source_files'].items()):raise RuntimeError('Historical input changed')
    checkpoint()
    if len(results)==35:finalize(output)
    elif errors:raise RuntimeError('Replay interrupted; completed question scores preserved; see unscored_errors')


def finalize(output):
    summary=read(output/'summary.json');rows=summary['results'];inventory=read(output/'graph_inventory.json')
    sources,questions,gold,metric=load_inputs();manifest=read(output/'manifest.json');details=[];success=0;attempts=0
    if summary['status']!='completed' or len(rows)!=35:raise ValueError('Incomplete replay')
    for row,q,entry in zip(rows,questions,inventory):
        folder=output/'questions'/f"{row['sequence']:03d}";trace=read(folder/'agent_trace.json');audit=read(folder/'input_audit.json')
        if sha(folder/'graph.json')!=entry['source_graph_sha256']:raise ValueError('Graph changed')
        if audit['agent_schema_sha256']!=manifest['schema_sha256'] or audit['functions_sha256']!=manifest['functions_sha256']:raise ValueError('Wrong frozen kernel')
        if score(trace,gold[q['id']],metric)!=row['metrics']:raise ValueError('Score mismatch')
        for event in trace['events']:
            if event['schema_sha256']!=manifest['schema_sha256'] or event['function_library_sha256']!=manifest['functions_sha256']:raise ValueError('Wrong event S/F')
            attempts+=event['action']['action']=='call_function';success+='result_id' in event.get('observation',{})
        online=read(baseline/'train/questions'/f"{row['sequence']:03d}"/'result.json')['final']
        rebuilt=read(baseline/'train_replay/questions'/f"{row['sequence']:03d}"/'result.json')['metrics']
        details.append({**row,'gold':gold[q['id']]['answer_text'],'online_training':online,'historical_rebuilt':rebuilt,
            'reason':trace.get('reason'),'error':trace.get('error'),'execution_errors':[e['observation']['error'] for e in trace['events'] if e.get('observation',{}).get('error')],
            'graph_file':str(folder/'graph.json'),'trace_file':str(folder/'agent_trace.json')})
    if any(sha(Path(p))!=h for p,h in manifest['guarded_source_files'].items()):raise ValueError('Original experiment files changed')
    selection=read(PREPARED/'selection_manifest.json')
    if any(sha(Path(p))!=h for p,h in selection['raw_inputs_sha256'].items()):raise ValueError('Original data changed')
    retained=[r['sequence'] for r in details if r['online_training']['em']==1 and r['metrics']['em']==1]
    lost=[r['sequence'] for r in details if r['online_training']['em']==1 and r['metrics']['em']!=1]
    stats={'status':'passed','questions':35,'graph_files_byte_identical':True,'build_calls':0,
        'S_F_G_unchanged':True,'official_scores_recomputed':35,'raw_inputs_unchanged':True,
        'compatible_graphs':sum(x['compatibility']['status']=='passed' for x in inventory),
        'incompatible_graphs':sum(x['compatibility']['status']!='passed' for x in inventory),
        'function_call_attempts':attempts,'successful_function_calls':success,
        'original_correct_retained':retained,'original_correct_lost':lost,
        'outcomes':dict(Counter('correct' if r['metrics']['em']==1 else 'no_answer' if r['metrics']['answer'] is None else 'wrong_answer' for r in details))}
    s.save(output/'audit.json',stats);s.save(output/'question_results.json',details)
    def pct(v):return f'{v*100:.2f}%'
    def cell(v):return str(v).replace('|','/').replace('\n',' ')
    def answer(m):return '拒答/无答案' if m['answer'] is None else cell(m['answer']['value'])
    online=read(baseline/'train/summary.json');historical=read(baseline/'train_replay/summary.json')
    lines=['# 冻结S/F＋原训练图：35题回放','',
        '本次只重新运行Agent及必要的参数提取。直接读取同一题训练当轮保存的graph_adopted.json，不重新构图、不修图、不更新S/F，也不调用Judge。每题仅使用自己的图。',
        'S/F使用此前完整35题训练最终冻结的版本：46类、24函数；不是各轮旧S/F，也不是Go单题测试得到的新S/F。',
        '当前使用Go的deepseek-v4.1-flash，与历史DeepSeek官网运行不同。本次没有额外运行同模型重构图对照，因此分差不能单独归因于图的变化。',
        '', '| 设置 | 题数 | EM | F1 |','|---|---:|---:|---:|',
        f"| 历史在线训练（各轮S/F/G） | 35 | {pct(online['em'])} | {pct(online['f1'])} |",
        f"| 历史冻结S/F＋重构图 | 35 | {pct(historical['em'])} | {pct(historical['f1'])} |",
        f"| 本次冻结S/F＋原训练图，Go | 35 | {pct(summary['em'])} | {pct(summary['f1'])} |",
        '',f"原在线正确13题，本次保住{len(retained)}题：{retained}；未保住：{lost}。",
        f"最终S结构检查通过的旧图{stats['compatible_graphs']}份，存在兼容问题{stats['incompatible_graphs']}份。兼容检查仅记录，没有修改图或阻止Agent尝试。Schema结构兼容不代表语义与查询结果一定正确。",
        f"函数调用{attempts}次，成功返回{success}次；结果分类{stats['outcomes']}。",
        '固定原图后仍可能退化：最终S/F与当轮版本不同、最终工具目录影响选择、旧图缺少新函数要求的属性，以及模型生成波动。请结合逐题轨迹判断，不能只看总分确定根因。',
        '', '## 文件与字段','',
        '- schema_frozen.json / functions_frozen.json / schema_frozen.owl：本次实际使用的历史最终冻结S/F及OWL副本。',
        '- graph_inventory.json：每题原图路径及字节摘要；training_schema_sha256是构图时旧S，agent_schema_sha256是本次最终S；compatibility记录结构问题。',
        '- questions/001—035/graph.json：原图的字节一致副本；agent_trace.json是新回答；result.json是新评分；input_audit.json核对输入版本。',
        '- summary.json：status/completed/expected表示进度；em/f1为已完成题的平均分；unscored_errors是未计分的网络/工程失败，不把它们伪装成答错。',
        '- question_results.json：gold标准答案、metrics新评分、online_training和historical_rebuilt历史评分、execution_errors执行错误及原文件路径。',
        '- audit.json：原图/S/F不变、官方评分重算、兼容数量、调用数量和原正确题保留情况；passed不表示问答正确。',
        '- manifest.json与implementation_snapshot：模型、提示词、源文件摘要和代码快照，不含密钥。',
        '', '## 逐题对照','', '| 题号 | 标准答案 | 历史在线EM | 历史重构EM | 本次答案 | 本次EM | 本次F1 |',
        '|---|---|---:|---:|---|---:|---:|']
    lines += [f"| {r['sequence']} | {cell(r['gold'])} | {r['online_training']['em']:.2f} | {r['historical_rebuilt']['em']:.2f} | {answer(r['metrics'])} | {r['metrics']['em']:.2f} | {r['metrics']['f1']:.2f} |" for r in details]
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print('COMPLETED',pct(summary['em']),pct(summary['f1']),'retained',retained,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=OUTPUT)
    parser.add_argument('--baseline',type=Path,default=BASELINE)
    parser.add_argument('--workers',type=int,default=2);args=parser.parse_args()
    if not 1<=args.workers<=3:parser.error('workers must be 1..3')
    run(args.output,args.workers,args.baseline)
