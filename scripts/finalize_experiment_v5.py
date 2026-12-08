"""Collect final graphs, Cypher, audits and a plain Chinese experiment report."""
from collections import Counter,defaultdict
from copy import deepcopy
import json
from pathlib import Path
import shutil
from experiment_data_v5 import ROOT,EXPERIMENT,PREPARED,load_inputs,read,model_roles
from export_instance_graph_neo4j import convert,cypher
from fibo_hybridqa import sequential_schema_v4 as s
from validate_schema_pilot import reason


def save(path,value):s.save(path,value)
def human(value):return json.dumps(value,ensure_ascii=False) if isinstance(value,(list,dict)) else str(value)
def link(path,label=None):return '['+(label or path.name)+']('+str(path.resolve()).replace('\\','/')+')'


def collect_graphs(split,run_folder,schema):
    sources,questions,gold,_=load_inputs(split);graphs=[];exports=[];all_nodes=defaultdict(list);all_edges=defaultdict(list)
    destination=EXPERIMENT/'cypher'/split;destination.mkdir(parents=True,exist_ok=True)
    actions=Counter();ops=Counter();outcomes=Counter();failures=[];question_rows=[]
    manifest=read(run_folder/'manifest.json');functions=read(run_folder/'functions_frozen.json')
    assert s.digest(schema)==manifest['schema_sha256'] and s.digest(functions)==manifest['functions_sha256']
    for n,q in enumerate(questions,1):
        folder=run_folder/'questions'/f'{n:03d}';g=read(folder/'graph.json');trace=read(folder/'agent_trace.json');result=read(folder/'result.json')
        if g['context_id']!=q['context_id']:raise ValueError('Wrong source context')
        material=s.source_material(sources[q['context_id']])
        for key in ('entities','object_facts','data_facts'):
            for item in g[key]:s.check_evidence(item['evidence'],material)
        graph_id='new35v5:'+split+':q'+f'{n:03d}'
        nodes,edges=convert(g,graph_id)
        outfile=destination/f'q{n:03d}.cypher'
        if nodes:outfile.write_text(cypher(nodes,edges),encoding='utf-8')
        else:outfile.write_text("RETURN 'This question has no valid graph entities; inspect its graph issues.' AS message;\n",encoding='utf-8')
        for k,v in nodes.items():all_nodes[k].extend(v)
        for k,v in edges.items():all_edges[k].extend(v)
        graphs.append({'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'graph_id':graph_id,**g})
        exports.append({'sequence':n,'question_id':q['id'],'graph_id':graph_id,'file':outfile.name,
                        'entities':len(g['entities']),'relations':len(g['object_facts']),'data_facts':len(g['data_facts'])})
        results={}
        for event in trace['events']:
            action=event['action'];actions[action['action']]+=1
            if action['action'] not in ('call_function','finish','abstain'):failures.append({'sequence':n,'reason':'forbidden action'})
            if event.get('schema_sha256')!=manifest['schema_sha256'] or event.get('function_library_sha256')!=manifest['functions_sha256']:
                failures.append({'sequence':n,'reason':'S/F input digest missing or changed'})
            obs=event.get('observation',{})
            if 'result_id' in obs:
                results[obs['result_id']]=obs
                ops.update(step['operator'] for step in obs['trace'])
        if trace.get('answer'):
            executed=results.get(trace.get('result_id'),{})
            if trace['answer']['value']!=executed.get('value') or not trace.get('support'):
                failures.append({'sequence':n,'reason':'answer differs from function output or lacks support'})
        record=gold[q['id']]['record']
        outcome=('exact_match' if result['metrics']['em']==1 else
            'build_validation_failure' if not g['entities'] else
            'abstained' if trace.get('abstained') else 'answer_mismatch')
        outcomes[outcome]+=1
        question_rows.append({'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
            'gold_answer':record['answer'],'gold_scale':record.get('scale',''),'prediction':trace.get('answer'),
            'metrics':result['metrics'],'outcome':outcome,'abstained':trace.get('abstained',False),'stop_reason':trace.get('reason'),
            'execution_errors':[e['observation']['error'] for e in trace['events'] if 'error' in e.get('observation',{})],
            'graph':str((folder/'graph.json').resolve()),'cypher':str(outfile.resolve())})
    combined=destination/'all_graphs.cypher'
    combined.write_text(cypher(all_nodes,all_edges) if all_nodes else "RETURN 'No valid graph entities' AS message;\n",encoding='utf-8')
    save(destination/'export_manifest.json',{'split':split,'graphs':exports,'writes_to_database':False})
    save(EXPERIMENT/'graphs'/f'{split}_final.json',{'schema_sha256':s.digest(schema),'split':split,'graphs':graphs})
    audit={'status':'passed' if not failures else 'failed','failures':failures,'questions':len(questions),
           'agent_inputs':['question','frozen_schema','frozen_function_specs','history/results'],
           'actions':dict(actions),'internal_operators':dict(ops),'outcomes':dict(outcomes),'context_evidence_checked':True,
           'schema_functions_unchanged':True,'empty_graphs':sum(not g['entities'] for g in graphs)}
    save(run_folder/'audit.json',audit)
    if failures:raise ValueError('Execution audit failed: '+human(failures[:3]))
    return question_rows,audit


def run():
    training=EXPERIMENT/'train';replay=EXPERIMENT/'train_replay';test=EXPERIMENT/'test'
    train_summary=read(training/'summary.json');replay_summary=read(replay/'summary.json');test_summary=read(test/'summary.json')
    if train_summary['completed']!=35 or replay_summary['completed']!=35 or test_summary['completed']!=15:
        raise ValueError('Experiment incomplete')
    if not train_summary.get('freeze_ready'):raise ValueError('Unresolved training runtime incidents')
    runtime_audit=read(training/'runtime_incident_audit.json')
    if runtime_audit['status']!='passed' or runtime_audit['answers_or_scores_changed']:
        raise ValueError('Training runtime audit failed or changed scores')
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    frozen=EXPERIMENT/'frozen';frozen.mkdir(exist_ok=True)
    for src,dest in [('schema_final.json','schema.json'),('schema_final.owl','schema.owl'),('functions_final.json','functions.json')]:
        shutil.copy2(training/src,frozen/dest)
    logical=reason(frozen/'schema.owl');save(frozen/'logical_validation.json',logical)
    if logical['status']!='passed':raise ValueError('Final frozen OWL failed HermiT validation')
    save(frozen/'manifest.json',{'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),
        'model_roles':model_roles(),'fibo_enabled':False,'agent_inputs':['schema','function_specs','question','history'],
        'test_manifest':read(test/'manifest.json'),'base_operator_manifest':s.operator_manifest()})
    train_rows,train_audit=collect_graphs('train',replay,schema)
    test_rows,test_audit=collect_graphs('test',test,schema)
    online=[];rounds=[]
    for n in range(1,36):
        folder=training/'questions'/f'{n:03d}';result=read(folder/'result.json');diag=read(folder/'diagnosis.json')
        if read(folder/'diagnosis_model.json')['model']!='qwen3.8-flash':raise ValueError('Judge role mismatch')
        g=read(folder/'graph_adopted.json');online.append({'sequence':n,'question_id':result['question_id'],**g})
        gate=read(folder/'repair_gate.json') if (folder/'repair_gate.json').exists() else None
        rounds.append({'sequence':n,'initial':result['initial'],'final':result['final'],'categories':result['issue_categories'],
            'diagnosis':diag,'gate':gate,'repair_error':read(folder/'repair_error.json') if (folder/'repair_error.json').exists() else None})
    save(EXPERIMENT/'graphs'/'train_online.json',{'scope':'online per-round schema versions, not all final schema','graphs':online})
    save(EXPERIMENT/'question_results.json',{'train_final_replay':train_rows,'test':test_rows})
    save(EXPERIMENT/'training_rounds.json',rounds)
    initial_em=sum(r['initial']['em'] for r in rounds)/35;initial_f1=sum(r['initial']['f1'] for r in rounds)/35
    summary={'train_questions':35,'test_questions':15,'schema_counts':{k:len(v) for k,v in schema.items()},'frozen_functions':len(functions),
        'train_online_initial':{'em':initial_em,'f1':initial_f1},
        'train_online_final':{k:train_summary[k] for k in ('em','f1')},
        'train_final_replay':{k:replay_summary[k] for k in ('em','f1')},'test':{k:test_summary[k] for k in ('em','f1')},
        'repairs_attempted':sum(bool(r['diagnosis']['issues']) for r in rounds),
        'schema_repairs_adopted':sum(r['gate'] is not None and r['gate']['schema_status']=='adopted' for r in rounds),
        'function_repairs_adopted':sum(r['gate'] is not None and r['gate']['function_status']=='adopted' for r in rounds),
        'train_audit':train_audit,'test_audit':test_audit,'model_roles':model_roles(),'fibo_enabled':False,
        'frozen_owl_status':logical['status'],
        'training_runtime_audit':{'original_claims':runtime_audit['original_runtime_claims'],
            'remaining_runtime_defects':runtime_audit['remaining_runtime_defects'],
            'answers_or_scores_changed':runtime_audit['answers_or_scores_changed']}}
    save(EXPERIMENT/'experiment_summary.json',summary)
    percent=lambda value:f'{value*100:.2f}'
    manifest=read(PREPARED/'selection_manifest.json')
    lines=['# 新35题训练与15题测试：Schema + F驱动问答','',
        '本次暂不引入FIBO。Schema起草、构图、函数组合/修复、参数提取和Agent使用DeepSeek；Judge单独使用qwen3.8-flash。',
        'Agent显式看到Schema的语义结构及函数库说明，依据两者规划，再由函数操作按Schema建立的当前上下文实例图；测试时Schema和F均冻结，不读标准答案、不直接查原文或调用基础算子。',
        '', '## 数据和协议','',
        f"训练35题/{manifest['splits']['train']['contexts']}上下文；测试15题/{manifest['splits']['test']['contexts']}上下文。使用原始TAT-QA train/test_gold不同划分，排除旧35/15及四题实验的全部上下文，训练/测试UID和内容指纹均分离。",
        '按答案类型抽样以覆盖计算、单项/多项抽取和计数，未根据系统答对与否选择样本。每题最多一次联合修复；编译/构图验证失败明确记录，不当作正确。训练从空S/F开始。',
        '同一上下文的不同题各自构图，构图输入只有当前完整语料与Schema；起草使用当前问题、表头/最多三行样例和文本。训练标准答案只用于评分、诊断和监督验收。',
        '训练第13题暴露HermiT不支持xsd:date的工程问题，受影响旧记录已隔离并从第13题重跑。JSON/runtime继续使用date并检查日历有效性；OWL使用带格式限制的ISO日期字符串类型，不伪造时间戳，也不声称具备日历顺序推理。修复版本及原始失败记录保留。',
        '', '## 结果','', '| 阶段 | 题数 | EM（%） | F1（%） |','|---|---:|---:|---:|',
        f'| 在线训练：当题修复前 | 35 | {percent(initial_em)} | {percent(initial_f1)} |',
        f"| 在线训练：采纳修复后 | 35 | {percent(train_summary['em'])} | {percent(train_summary['f1'])} |",
        f"| 最终S/F冻结后重构训练图并回放 | 35 | {percent(replay_summary['em'])} | {percent(replay_summary['f1'])} |",
        f"| 新15题冻结测试 | 15 | {percent(test_summary['em'])} | {percent(test_summary['f1'])} |",'',
        '在线训练每题使用的是当时版本，冻结回放使用最后版本，因此两者不应混为同一项训练准确率。与此前四题实验的数据不同，不能直接把分数差归因于规模。15题样本仍小，测试结果不代表稳定泛化能力。',
        '', '## 结果分析','',
        '本次测试15题全部拒答，EM和F1均为0。15份测试图均非空；Agent只尝试过1次函数调用，该次因输出类型不符合约定失败。因此当前结果不能解释为测试图完全没建出来，也不能仅归因于计算能力。',
        '从冻结函数定义看，很多函数绑定了某种具体指标和固定任务，例如“航运收入两年比值”。即便年份能变化，也不能用它回答“航运收入两年平均值”或“同年费用占收入比例”。测试时不能新增函数或直接调用基础算子，所以这些问题会拒答。这说明当前函数组合主要学会了训练题的具体解法，复用范围还不够。',
        'Schema也累积了不少细分类和日期类。44个类并不代表覆盖所有财报概念；新题涉及政府补助、限制性股票和波动率等，仍可能缺少合适的概念或属性。Agent的拒答理由只是模型判断，需要结合图和函数逐项核实，不能当成已证实的全部根因。',
        '冻结训练回放比在线训练少答对3题：第9题重构图缺少函数所需的名称属性；第13题查询未找到目标权益项目；第16题文本表述差异导致EM为0、F1为0.78。另有3题构图未通过单位检查，已经保留空图及错误，不能作为有效实例图使用。',
        '这次流程已经跑通，但泛化效果没有达到目标。下一轮应先在训练数据上把“指标、年份、运算类型”的可变部分合理参数化，并检验同一函数跨上下文执行；同时加强Schema必需属性与重构图的核对。当前15题已经被评测和分析，后续若据此改进，需要另留新测试集；本次0分结果不能覆盖或删除。',
        f"最终Schema规模：{summary['schema_counts']}；冻结函数{len(functions)}个。",
        f"冻结训练回放结果分类：{dict(train_audit['outcomes'])}；测试结果分类：{dict(test_audit['outcomes'])}。exact_match是完全答对，build_validation_failure是构图未通过检查，abstained是Agent拒答，answer_mismatch是已回答但与标准答案不完全一致。",
        '最终冻结OWL已再次通过HermiT逻辑校验。这个检查证明逻辑一致，不等于证明概念命名、覆盖范围和原文理解全部正确。',
        f"有诊断问题的轮数{summary['repairs_attempted']}；结构补丁采纳{summary['schema_repairs_adopted']}轮；函数补丁采纳{summary['function_repairs_adopted']}轮。",
        f"Qwen原先标记了{runtime_audit['original_runtime_claims']}条阻塞性执行器问题。训练后使用真实执行记录、官方评分和独立程序探针复核，剩余已确认执行器缺陷为{runtime_audit['remaining_runtime_defects']}条。原始诊断和失败成绩没有改写。复核只纠正问题分类，不能算一次成功修复，也不把失败题改成正确。",
        '诊断文本也可能出错。例如第23题的复核解释仍混淆百分数表示；是否答对以官方评分为准。对应程序探针证明原函数在补齐图谱后能工作，但该探针没有替换训练答案。',
        '', '## 产物位置','', '| 内容 | 位置 |','|---|---|']
    paths=[('训练集（语料/问题/独立标准答案）',PREPARED/'train'),('测试集（语料/问题/独立标准答案）',PREPARED/'test'),
        ('划分与原始数据溯源',PREPARED/'selection_manifest.json'),('最终Schema',frozen/'schema.json'),('Schema的OWL',frozen/'schema.owl'),
        ('最终冻结F',frozen/'functions.json'),('训练最终Schema实例图（35题汇总）',EXPERIMENT/'graphs/train_final.json'),
        ('训练期间逐轮实例图',EXPERIMENT/'graphs/train_online.json'),('测试实例图（15题汇总）',EXPERIMENT/'graphs/test_final.json'),
        ('训练每题图/轨迹/得分',replay/'questions'),('测试每题图/轨迹/得分',test/'questions'),
        ('训练Cypher（每题及合并）',EXPERIMENT/'cypher/train'),('测试Cypher（每题及合并）',EXPERIMENT/'cypher/test'),
        ('逐题标准答案/模型答案',EXPERIMENT/'question_results.json'),('逐轮诊断/修复',EXPERIMENT/'training_rounds.json'),
        ('执行器问题独立复核',training/'runtime_incident_audit.json')]
    for label,path in paths:lines.append('| '+label+' | '+link(path)+' |')
    for title,rows in [('训练最终冻结回放逐题',train_rows),('测试逐题',test_rows)]:
        lines+=['','## '+title,'','| 序号 | 问题 | 标准答案（原单位） | 模型答案 | EM | F1 |','|---|---|---|---|---:|---:|']
        for r in rows:
            values=[str(r['sequence']),r['question'],human(r['gold_answer'])+' '+r['gold_scale'],human(r['prediction']),str(r['metrics']['em']),str(r['metrics']['f1'])]
            lines.append('| '+' | '.join(v.replace('|','/').replace('\n',' ') for v in values)+' |')
    lines+=['','## 新文件字段说明','',
        '- prepared/*/sources.jsonl：当前上下文表格/段落，不含答案。questions.jsonl：题号、问题、context_id。gold.jsonl：独立reference.record原始标准答案及标注，仅评分和训练诊断使用。',
        '- frozen/schema.json：classes、object_properties、data_properties、constraints；schema.owl为对应OWL导出；functions.json的parameters/steps/output_step/schema_dependencies记录参数、算子组合、返回步骤和Schema依赖。',
        '- graphs/*_final.json：schema_sha256锁定最终Schema；graphs每项sequence/question_id/context_id/graph_id定位题目，entities实体、object_facts关系、data_facts属性、unit单位倍率、evidence源证据、issues/quarantined问题记录。train_online.json逐图可能对应不同Schema摘要。',
        '- Cypher中的uid含实验/训练或测试/题号，避免不同题图混在一起；data_属性名保存原报值，__unit和__multiplier保存单位与倍率，evidence_json/data_facts_json保留完整原记录。未向Neo4j自动写入。',
        '- question_results.json：question原问题，gold_answer/gold_scale标准答案与单位，prediction模型答案，metrics.em/f1为得分，outcome为程序判断的结果分类，abstained为是否拒答，stop_reason为停止原因，execution_errors为执行错误列表，graph/cypher为原文件位置。',
        '- training_rounds.json：initial/final修复前后评分，categories问题类型，diagnosis为Qwen诊断，gate为独立验收结果，repair_error为失败信息。',
        '- experiment_summary.json：各阶段em/f1、schema_counts规模、frozen_functions函数数、修复采纳数、模型分工与审计。frozen/manifest.json锁定S/F摘要和测试协议，不含密钥。',
        '- train_replay/audit.json和test/audit.json：检查每步显式S/F摘要、动作范围、答案来自执行结果、证据属于单个正确上下文；失败会阻止报告生成。',
        '- train/runtime_incident_audit.json：original_runtime_claims为原先执行器问题数；remaining_runtime_defects为复核后仍阻塞的问题数；records包含原诊断original、模型复核reassessment和程序证据proofs。answers_or_scores_changed=false表示没有改动历史答案和分数。模型解释供分析，评分和程序证据优先。',
        '', '指标使用TAT-QA官方EM/F1实现。数值函数输出可能已换算为基础单位，表中标准答案按原标注单位展示，因此比较时同时看gold_scale。']
    (EXPERIMENT/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('train_audit','test_audit','model_roles')},ensure_ascii=False,indent=2))


if __name__=='__main__':run()
