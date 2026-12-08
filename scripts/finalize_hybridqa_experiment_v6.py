"""Collect v6 35/15 results, evidence audits, graphs/Cypher and Chinese report."""
import argparse
from collections import Counter,defaultdict
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.paper_function_agent_v6 import grounded_answer
from export_instance_graph_neo4j import convert,cypher
from experiment_data_hybridqa_v1 import ROOT,PREPARED,load_inputs,read,sha

EXPERIMENT=ROOT/'outputs/hybridqa_football_35_15_v6'


def review_training(experiment,online):
    rows=[];previous_schema={};previous_functions={}
    for r in online:
        folder=experiment/'train/questions'/f"{r['sequence']:03d}"
        result=read(folder/'result.json');schema=read(folder/'schema_adopted.json')
        functions={f['id']:f for f in read(folder/'functions_adopted.json')}
        diagnosis=read(folder/'diagnosis.json')
        delta={}
        for kind,elements in schema.items():
            before={x['id']:x for x in previous_schema.get(kind,[])};after={x['id']:x for x in elements}
            delta[kind]={'added':sorted(after.keys()-before.keys()),'removed':sorted(before.keys()-after.keys()),
                'modified':sorted(k for k in before.keys()&after.keys() if before[k]!=after[k])}
        rows.append({'sequence':r['sequence'],'question':r['question'],'gold':r['gold'],
            'initial':result['initial'],'final':result['final'],'diagnosis':diagnosis,
            'repair_attempted':(folder/'repair_patch.json').exists() or (folder/'repair_error.json').exists(),
            'repair_error':read(folder/'repair_error.json') if (folder/'repair_error.json').exists() else None,
            'repair_gate':read(folder/'repair_gate.json') if (folder/'repair_gate.json').exists() else None,
            'schema_delta':delta,'function_delta':{'added':sorted(functions.keys()-previous_functions.keys()),
                'removed':sorted(previous_functions.keys()-functions.keys()),
                'modified':sorted(k for k in functions.keys()&previous_functions.keys() if functions[k]!=previous_functions[k])},
            'final_outcome':r['outcome'],'final_reason':r['reason'],'execution_errors':r['execution_errors']})
        previous_schema=schema;previous_functions=functions
    s.save(experiment/'train_round_review.json',{'rounds':rows,'scores_source':'original train/questions/*/result.json; unchanged'})
    def cell(v):return str(v).replace('|','/').replace('\n',' ')
    def answer(m):return '拒答/无答案' if m.get('answer') is None else cell(m['answer']['value'])
    categories={'schema':'本体结构','graph':'图谱事实/绑定','function':'函数程序','function_coverage':'工具覆盖不足',
        'slots':'参数提取','executor':'执行器（原始标签）','answer_output':'答案格式'}
    lines=['# 35题逐轮训练记录','',
        '标准答案仅用于训练后的评分和Judge诊断。下面保留原始诊断，不用复核标签覆盖历史记录；冻结回放成绩另见report_zh.md。',
        '', '| 题号 | 标准答案 | 初答 | 采纳后答案 | 初答EM | 最终EM | Judge问题类别 |',
        '|---|---|---|---|---:|---:|---|']
    lines += [f"| {r['sequence']} | {cell(r['gold'])} | {answer(r['initial'])} | {answer(r['final'])} | {r['initial']['em']:.2f} | {r['final']['em']:.2f} | {', '.join(dict.fromkeys(categories[i['category']] for i in r['diagnosis']['issues']))} |" for r in rows]
    for r in rows:
        lines += ['',f"## 第{r['sequence']}题",'',r['question'],'',f"标准答案：{r['gold']}。初答：{answer(r['initial'])}；采纳后：{answer(r['final'])}。",
            f"是否尝试修复：{'是' if r['repair_attempted'] else '否'}。最终结果：{'完全正确' if r['final']['em']==1 else '未完全答对'}。",
            'Schema变化：'+cell({k:{key:len(ids) for key,ids in v.items()} for k,v in r['schema_delta'].items()})+'。',
            '函数变化：'+cell(r['function_delta'])+'。']
        if r['repair_error']:lines+=['修复未通过：'+cell(r['repair_error'])]
        for issue in r['diagnosis']['issues']:
            lines+=['',f"- {categories[issue['category']]}：{issue['observation']}",f"  建议修复：{issue['repair_action']}"]
        if r['execution_errors']:lines+=['','实际工具错误：'+cell(r['execution_errors'])]
    lines+=['','## JSON字段','',
        '`rounds`是35轮记录；`initial`和`final`是原始初答与采纳后评分；`diagnosis`是Judge原诊断；`repair_attempted`表示尝试过修复，不保证补丁采纳或答对；`repair_error`是修复失败记录；`repair_gate`是采纳检查；`schema_delta`和`function_delta`按ID列出相对上一轮的新增、删除、修改；`final_outcome`和`execution_errors`分别是最终结果类型和实际工具错误。']
    (experiment/'train_round_review_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def collect(experiment,kind,split):
    online=kind=='train_online';run=experiment/('train' if online else 'train_replay' if split=='train' else 'test')
    sources,questions,gold,_=load_inputs(split);graphs=[];rows=[];failures=[];actions=Counter();outcomes=Counter()
    nodes=defaultdict(list);edges=defaultdict(list);destination=experiment/'cypher'/kind;destination.mkdir(parents=True,exist_ok=True)
    successful_calls=0;questions_with_calls=0;direct_abstentions=0
    if not online:
        schema=read(run/'schema_frozen.json');functions=read(run/'functions_frozen.json');manifest=read(run/'manifest.json')
        if s.digest(schema)!=manifest['schema_sha256'] or s.digest(functions)!=manifest['functions_sha256']:raise ValueError('Frozen kernel hash mismatch')
    for n,q in enumerate(questions,1):
        folder=run/'questions'/f'{n:03d}'
        if online:
            schema=read(folder/'schema_adopted.json');functions=read(folder/'functions_adopted.json')
            g=read(folder/'graph_adopted.json');result=read(folder/'result.json');metrics=result['final']
            # Online final may be a candidate or adopted re-answer; scores in result.json are authoritative.
            trace=read(folder/'adopted_reanswer.json') if (folder/'adopted_reanswer.json').exists() else (
                read(folder/'candidate/agent_trace.json') if (folder/'repair_gate.json').exists()
                and read(folder/'repair_gate.json')['function_status']=='adopted' else read(folder/'initial/agent_trace.json'))
        else:
            g=read(folder/'graph.json');trace=read(folder/'agent_trace.json');result=read(folder/'result.json');metrics=result['metrics']
        if g['context_id']!=q['context_id']:raise ValueError('Cross-question graph context')
        core={k:g.get(k,[]) for k in ('entities','object_facts','data_facts','issues')}
        check_graph(core,schema,s.source_material(sources[q['context_id']]))
        ids=[x['id'] for k in ('entities','object_facts','data_facts') for x in g[k]]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate normalized graph IDs')
        has_calls=any(e['action']['action']=='call_function' for e in trace['events'])
        questions_with_calls+=has_calls
        direct_abstentions+=bool(g['entities'] and trace.get('abstained') and not has_calls)
        results={};library={f['id'] for f in functions}
        for event in trace['events']:
            a=event['action'];actions[a['action']]+=1
            if a['action'] not in ('call_function','finish','abstain'):failures.append({'sequence':n,'reason':'undeclared action'})
            if not online and (event.get('schema_sha256')!=s.digest(schema) or event.get('function_library_sha256')!=s.digest(functions)):
                failures.append({'sequence':n,'reason':'frozen S/F changed or missing digest'})
            observation=event.get('observation',{})
            if 'result_id' in observation:
                successful_calls+=1
                if a.get('function_id') not in library and not online:failures.append({'sequence':n,'reason':'tool outside F'})
                results[observation['result_id']]=observation
        if trace.get('answer') and not online:
            refs=trace.get('support_result_ids',[])
            if not refs or any(r not in results for r in refs):failures.append({'sequence':n,'reason':'unknown answer result reference'})
            else:grounded_answer(trace['answer'],[results[r] for r in refs])
            if not trace.get('support'):failures.append({'sequence':n,'reason':'missing answer provenance'})
        gid='hybridqa35v6:'+kind+':q'+f'{n:03d}';ns,es=convert(g,gid)
        script=destination/f'q{n:03d}.cypher'
        script.write_text(cypher(ns,es) if ns else "RETURN 'Empty failed graph; inspect graph issues' AS message;\n",encoding='utf-8')
        for k,v in ns.items():nodes[k].extend(v)
        for k,v in es.items():edges[k].extend(v)
        graphs.append({'sequence':n,'question_id':q['id'],'graph_id':gid,'schema_sha256':s.digest(schema),**g})
        outcome='exact_match' if metrics['em']==1 else 'build_failure' if not g['entities'] else 'abstained' if trace.get('abstained') else 'answer_mismatch'
        outcomes[outcome]+=1
        rows.append({'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
            'gold':gold[q['id']]['answer_text'],'prediction':metrics.get('answer',trace.get('answer')),'metrics':metrics,
            'outcome':outcome,'reason':trace.get('reason'),'execution_errors':[e['observation']['error'] for e in trace['events'] if 'error' in e.get('observation',{})],
            'graph_file':str(folder/('graph_adopted.json' if online else 'graph.json')),'cypher_file':str(script)})
    (destination/'all_graphs.cypher').write_text(cypher(nodes,edges) if nodes else "RETURN 'No valid graph entities' AS message;\n",encoding='utf-8')
    s.save(experiment/'graphs'/(kind+'.json'),{'kind':kind,'graphs':graphs,
        'schema_policy':'per-round adopted Schema' if online else 'final frozen Schema'})
    stats={'questions':len(rows),'empty_graphs':sum(not g['entities'] for g in graphs),
        'entities':sum(len(g['entities']) for g in graphs),'object_facts':sum(len(g['object_facts']) for g in graphs),
        'data_facts':sum(len(g['data_facts']) for g in graphs),'actions':dict(actions),'outcomes':dict(outcomes),
        'quarantined':sum(len(g.get('quarantined',[])) for g in graphs),
        'unit_resolution_issues':sum(len(g.get('unit_resolution_issues',[])) for g in graphs),
        'constraint_issues':sum(len(g.get('constraint_issues',[])) for g in graphs),
        'successful_function_calls':successful_calls,'questions_with_function_calls':questions_with_calls,
        'direct_abstentions_with_nonempty_graph':direct_abstentions,
        'audit_failures':failures,'audit_status':'passed' if not failures else 'failed'}
    s.save(destination/'export_manifest.json',{'kind':kind,'writes_to_database':False,'graphs':len(graphs),'graph_id_prefix':'hybridqa35v6:'+kind})
    s.save(run/('online_artifact_audit.json' if online else 'audit.json'),stats)
    if failures:raise ValueError('Artifact audit failures: '+str(failures[:3]))
    return rows,stats


def run(experiment):
    folders=[experiment/n for n in ('train','train_replay','test')];summaries=[read(f/'summary.json') for f in folders]
    if any(v['status']!='completed' or v['completed']!=n for v,n in zip(summaries,(35,35,15))):raise ValueError('All phases must complete')
    selection=read(PREPARED/'selection_manifest.json')
    if any(sha(Path(p))!=h for p,h in selection['raw_inputs_sha256'].items()):raise ValueError('Original data changed')
    online,ons=collect(experiment,'train_online','train');replay,rps=collect(experiment,'train_final','train');test,tes=collect(experiment,'test_final','test')
    schema=read(experiment/'frozen/schema.json');functions=read(experiment/'frozen/functions.json')
    initial={m:sum(read(experiment/'train/questions'/f'{i:03d}'/'result.json')['initial'][m] for i in range(1,36))/35 for m in ('em','f1')}
    lost=[a['sequence'] for a,b in zip(online,replay) if a['metrics']['em']==1 and b['metrics']['em']!=1]
    summary={'online_initial':initial,'online_final':{m:summaries[0][m] for m in ('em','f1')},
        'frozen_train_replay':{m:summaries[1][m] for m in ('em','f1')},'test':{m:summaries[2][m] for m in ('em','f1')},
        'schema_counts':{k:len(v) for k,v in schema.items()},'constraint_kinds':dict(Counter(c['kind'] for c in schema['constraints'])),
        'functions':len(functions),'helpers':sum(not f['answer_ready'] for f in functions),
        'graphs':{'train_online':ons,'train_final':rps,'test_final':tes},'lost_after_rebuild':lost,
        'raw_inputs_verified':len(selection['raw_inputs_sha256']),'raw_inputs_unchanged':True,
        'function_admission':'execution_only','data_cube_enabled':False,'test_scope':'previously evaluated dev15 same-split comparison'}
    s.save(experiment/'experiment_summary.json',summary)
    s.save(experiment/'question_results.json',{'online_train':online,'frozen_train_replay':replay,'test':test})
    review_training(experiment,online)
    def pct(v):return f'{v*100:.2f}%'
    def cell(v):return str(v).replace('|','/').replace('\n',' ')
    def pred(r):return '拒答/无答案' if r['prediction'] is None else cell(r['prediction']['value'])
    def link(label,path):return f'[{label}](<{(experiment/path).resolve().as_posix()}>)'
    artifact_rows=[
        ('训练集35题',link('题目','prepared/train/questions.jsonl')+'、'+link('语料','prepared/train/sources.jsonl')+'、'+link('标准答案','prepared/train/gold.jsonl')),
        ('评测集15题',link('题目','prepared/test/questions.jsonl')+'、'+link('语料','prepared/test/sources.jsonl')+'、'+link('标准答案','prepared/test/gold.jsonl')),
        ('最终冻结S',link('Schema JSON','frozen/schema.json')+'、'+link('OWL','frozen/schema.owl')),
        ('最终冻结F',link('函数库','frozen/functions.json')),
        ('训练各轮图',link('35张图','graphs/train_online.json')+'、'+link('合并Cypher','cypher/train_online/all_graphs.cypher')),
        ('最终S重构训练图',link('35张图','graphs/train_final.json')+'、'+link('合并Cypher','cypher/train_final/all_graphs.cypher')),
        ('最终S构建评测图',link('15张图','graphs/test_final.json')+'、'+link('合并Cypher','cypher/test_final/all_graphs.cypher')),
        ('逐题记录',link('训练','train/questions')+'、'+link('冻结回放','train_replay/questions')+'、'+link('评测','test/questions')),
        ('成绩与修复对照',link('逐题结果JSON','question_results.json')+'、'+link('35轮修复对照','train_round_review_zh.md')),
        ('文件用途与字段',link('中文说明','文件说明_zh.md'))]
    lines=['# HybridQA足球：v6完整35训练与15题评测','',
        '原35题训练与15题dev评测，主表页面隔离；完整保留所选表格和关联原文，不修改原始数据。15题此前已经评测，本次是同一划分的诊断对照，不是新的独立泛化测试。',
        '从空Schema和空F顺序训练，每题最多一次联合修复。需求分析指导TBox起草；样例只供建模；HermiT检查逻辑；单题完整语料构图；函数经执行验证进入F；Agent使用S和F及当前图；之后Eval、Qwen Judge诊断。无Data Cube、无FIBO。',
        '训练结束后复核运行时标签，保留原诊断/分数，再冻结S/F。35题回放和15题评测均重新构图、每题独立客户端/缓存/图/S-F副本，冻结阶段不生成新函数或修改Schema。',
        '', '| 阶段 | 题数 | EM | F1 |','|---|---:|---:|---:|',
        *[f'| {label} | {n} | {pct(summary[key]["em"])} | {pct(summary[key]["f1"])} |' for label,n,key in [
            ('在线训练修复前',35,'online_initial'),('在线训练采纳后',35,'online_final'),('冻结重构训练回放',35,'frozen_train_replay'),('冻结评测',15,'test')]],
        '', f"最终Schema：{len(schema['classes'])}个类、{len(schema['object_properties'])}种关系、{len(schema['data_properties'])}个数据属性、{len(schema['constraints'])}条约束。函数{len(functions)}个，其中辅助函数{summary['helpers']}个。",
        f"约束包括：{summary['constraint_kinds'].get('some_values_from',0)}条存在性约束、{summary['constraint_kinds'].get('max_cardinality',0)}条最大数量约束、{summary['constraint_kinds'].get('exact_cardinality',0)}条精确数量约束、{summary['constraint_kinds'].get('min_cardinality',0)}条最小数量约束。",
        '', '## 分析','',
        f"在线答对但最终重构图回放丢失的题号：{lost}。训练中的临时图修复不会自动等价于冻结后的稳定抽取，须结合逐题记录判断。",
        f"评测结果分类：{tes['outcomes']}；实际动作统计：{tes['actions']}。不能把构图失败、拒答、工具执行错误和已回答但答错混为一类。",
        f"15题中有{tes['questions_with_function_calls']}题尝试调用函数，合计{tes['actions'].get('call_function',0)}次，成功返回结果{tes['successful_function_calls']}次；另有{tes['direct_abstentions_with_nonempty_graph']}题在图非空时直接拒答，{tes['empty_graphs']}题构图失败。函数在训练图上执行通过，不代表它在新题的图上也适用。",
        '动作统计包含失败尝试：call_function不等于调用成功，finish也可能被答案证据校验拒绝；实际作答情况看逐题结果。',
        f"冻结训练图{rps['entities']}实体/{rps['object_facts']}关系，空图{rps['empty_graphs']}；评测图{tes['entities']}实体/{tes['object_facts']}关系，空图{tes['empty_graphs']}。",
        'Schema逻辑一致、来源/类型审核和函数可执行，不等于Schema语义正确、图已经抽全或工具已具备泛化能力。输出预算与单次整段抽取仍可能遗漏事实。',
        '训练第12题曾因Judge引用索引遗漏输入中已有字段而中断，补齐真实记录别名及精确错误提示后续跑；前11题检查点和失败原响应保留，详见engineering_recovery.json及implementation_after_judge_reference_fix。未依据评测成绩调参。',
        '需求分析曾出现非原文字串引用而被拒绝，失败响应和相同设置的重试保存在retry_records。第15题后补充准确原文与错误引文的诊断反馈，仍严格要求字面证据，详见engineering_recovery_evidence.json。运行不属于完全无中断的一次调用。',
        '训练31题及冻结回放剩余4题时曾因API返回402而等待用户处理计费，之后用原检查点和缓存恢复；没有重置已完成题目的答案。',
        '', '## 文件位置','',
        '| 内容 | 路径 |','|---|---|',*[f'| {label} | {paths} |' for label,paths in artifact_rows], '',
        '- prepared/train、prepared/test：35/15输入及独立gold的相同内容副本；运行仍只读加载原prepared，文件摘要一致。',
        '- frozen/schema.json、schema.owl、functions.json：最终冻结的S、OWL和F。',
        '- graphs/train_online.json：训练当轮图，必须结合对应当轮Schema。',
        '- graphs/train_final.json、test_final.json：最终冻结S重新构建的训练图和评测图。',
        '- cypher/train_online、train_final、test_final：各自逐题与合并Cypher，只导出本地文件，没有写入Neo4j。',
        '- train/questions/001—035、train_replay/questions/001—035、test/questions/001—015：逐题输入/需求/图/函数验证/轨迹/评分记录。',
        '- runtime_review.json、freeze_readiness.json：原始executor标签的证据复核和冻结前检查，不改历史成绩。',
        '- experiment_summary.json、question_results.json：统计与逐题gold、预测、EM/F1、失败类型及文件路径。',
        '- train_round_review.json、train_round_review_zh.md：每轮Judge问题、修复是否尝试/通过、初答与采纳后答案、Schema和函数变化。',
        '', '## 逐题结果']
    for name,rows in [('在线训练',online),('冻结训练回放',replay),('冻结评测',test)]:
        lines+=['',f'### {name}','','| 题号 | 标准答案 | 最终答案 | EM | F1 |','|---|---|---|---:|---:|']
        lines += [f"| {r['sequence']} | {cell(r['gold'])} | {pred(r)} | {r['metrics']['em']:.2f} | {r['metrics']['f1']:.2f} |" for r in rows]
    (experiment/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print('Final report generated:',summary['online_final'],summary['frozen_train_replay'],summary['test'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--experiment',type=Path,default=EXPERIMENT);a=p.parse_args();run(a.experiment)
