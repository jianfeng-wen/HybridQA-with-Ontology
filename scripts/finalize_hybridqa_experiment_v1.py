"""Collect final graphs, Cypher, audits and a plain Chinese experiment report."""
from collections import Counter,defaultdict
from copy import deepcopy
import json
from pathlib import Path
import shutil
from experiment_data_hybridqa_v1 import ROOT,EXPERIMENT,PREPARED,load_inputs,read,model_roles,sha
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
        graph_id='hybridqafootballv1:'+split+':q'+f'{n:03d}'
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
        record=gold[q['id']]
        outcome=('exact_match' if result['metrics']['em']==1 else
            'build_validation_failure' if not g['entities'] else
            'abstained' if trace.get('abstained') else 'answer_mismatch')
        outcomes[outcome]+=1
        question_rows.append({'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
            'gold_answer':record['answer_text'],'gold_scale':'','prediction':trace.get('answer'),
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
    summaries=[read(p/'summary.json') for p in (training,replay,test)]
    if any(v['status']!='completed' or v['completed']!=n for v,n in zip(summaries,(35,35,15))):
        raise ValueError('Finish 35 training,35 replay and15 inference before finalization')
    tr,rp,te=summaries
    runtime=read(training/'runtime_incident_audit.json')
    if not tr.get('freeze_ready') or runtime['status']!='passed':raise ValueError('Unresolved runtime issues')
    selection=read(PREPARED/'selection_manifest.json')
    if any(sha(p)!=v for p,v in selection['raw_inputs_sha256'].items()):raise ValueError('Original HybridQA inputs changed')
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    frozen=EXPERIMENT/'frozen';frozen.mkdir(exist_ok=True)
    for a,b in [('schema_final.json','schema.json'),('schema_final.owl','schema.owl'),('functions_final.json','functions.json')]:
        shutil.copy2(training/a,frozen/b)
    logic=reason(frozen/'schema.owl');save(frozen/'logical_validation.json',logic)
    if logic['status']!='passed':raise ValueError('Frozen OWL failed validation')
    save(frozen/'manifest.json',{'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),
        'model_roles':model_roles(),'fibo_enabled':False,'test_manifest':read(test/'manifest.json'),
        'base_operator_manifest':s.operator_manifest(),'agent_inputs':['schema','function_specs','question','history/results']})
    train_rows,train_audit=collect_graphs('train',replay,schema)
    test_rows,test_audit=collect_graphs('test',test,schema)
    _,questions,gold,_=load_inputs('train');online=[];rounds=[]
    for n,q in enumerate(questions,1):
        folder=training/'questions'/f'{n:03d}';result=read(folder/'result.json');diagnosis=read(folder/'diagnosis.json')
        if read(folder/'diagnosis_model.json')['model']!='qwen3.8-flash':raise ValueError('Unexpected Judge')
        g=read(folder/'graph_adopted.json');online.append({'sequence':n,'question_id':q['id'],**g})
        rounds.append({'sequence':n,'question_id':q['id'],'question':q['question'],'gold_answer':gold[q['id']]['answer_text'],
            'initial':result['initial'],'final':result['final'],'diagnosis':diagnosis,
            'categories':result['issue_categories'],'gate':read(folder/'repair_gate.json') if (folder/'repair_gate.json').exists() else None,
            'stage_errors':{phase:read(folder/phase/'stage_error.json') for phase in ('initial','candidate') if (folder/phase/'stage_error.json').exists()},
            'repair_error':read(folder/'repair_error.json') if (folder/'repair_error.json').exists() else None})
    save(EXPERIMENT/'graphs/train_online.json',{'scope':'each round uses its then-adopted schema, not final schema','graphs':online})
    online_out=EXPERIMENT/'cypher/train_online';online_out.mkdir(parents=True,exist_ok=True)
    online_nodes=defaultdict(list);online_edges=defaultdict(list);online_exports=[]
    for g in online:
        graph_id='hybridqafootballv1:train_online:q'+f"{g['sequence']:03d}"
        nodes,edges=convert(g,graph_id);file=online_out/f"q{g['sequence']:03d}.cypher"
        file.write_text(cypher(nodes,edges) if nodes else "RETURN 'No valid graph entities in this training round' AS message;\n",encoding='utf-8')
        for key,values in nodes.items():online_nodes[key].extend(values)
        for key,values in edges.items():online_edges[key].extend(values)
        online_exports.append({'sequence':g['sequence'],'question_id':g['question_id'],'graph_id':graph_id,
            'schema_sha256':g['schema_sha256'],'file':file.name,'entities':len(g['entities']),'relations':len(g['object_facts'])})
    (online_out/'all_graphs.cypher').write_text(cypher(online_nodes,online_edges) if online_nodes else "RETURN 'No graph entities' AS message;\n",encoding='utf-8')
    save(online_out/'export_manifest.json',{'scope':'online adopted graphs with per-round Schema versions','graphs':online_exports,'writes_to_database':False})
    save(EXPERIMENT/'question_results.json',{'train_final_replay':train_rows,'test':test_rows})
    save(EXPERIMENT/'training_rounds.json',rounds)
    initial={k:sum(r['initial'][k] for r in rounds)/35 for k in ('em','f1')}
    schema_structure={'classes_with_primary_key':sum(bool(c['primary_key']) for c in schema['classes']),
        'named_parent_edges':sum(len(c['parents']) for c in schema['classes']),
        'constraint_kinds':dict(Counter(c['kind'] for c in schema['constraints']))}
    materialization={}
    for split in ('train','test'):
        gs=read(EXPERIMENT/f'graphs/{split}_final.json')['graphs']
        used_classes={e['class_id'] for g in gs for e in g['entities']}
        used_objects={f['predicate'] for g in gs for f in g['object_facts']}
        used_data={f['predicate'] for g in gs for f in g['data_facts']}
        materialization[split]={'used_classes':len(used_classes),'used_object_properties':len(used_objects),
            'used_data_properties':len(used_data),
            'max_entities_per_graph':max(len(g['entities']) for g in gs),
            'max_facts_per_graph':max(len(g['object_facts'])+len(g['data_facts']) for g in gs),
            'graphs_exceeding_prompt_size':sum(len(g['entities'])>40 or len(g['object_facts'])+len(g['data_facts'])>100 for g in gs),
            'binding_issues':sum(len(g.get('binding_issues',[])) for g in gs),
            'quarantined_facts':sum(len(g.get('quarantined',[])) for g in gs),
            'unmaterialized_classes':sorted({c['id'] for c in schema['classes']}-used_classes)}
    model_attempts=[]
    for path in (training/'cache').rglob('*.json'):
        record=read(path)
        for attempt in record.get('attempts',[]):
            model_attempts.append({'finish_reason':attempt.get('finish_reason'),'usage':attempt.get('usage') or {},
                                   'validation_error':attempt.get('validation_error')})
    model_diagnostics={'recorded_attempts':len(model_attempts),
        'output_truncations':sum(a['finish_reason'] not in (None,'stop') for a in model_attempts),
        'response_validation_failures':sum(bool(a['validation_error']) for a in model_attempts),
        'finish_reasons':dict(Counter(str(a['finish_reason']) for a in model_attempts))}
    summary={'dataset':'HybridQA football','train_questions':35,'test_questions':15,
        'train_main_pages':35,'test_main_pages':15,'schema_counts':{k:len(v) for k,v in schema.items()},
        'frozen_functions':len(functions),'schema_structure':schema_structure,'graph_materialization':materialization,
        'training_model_diagnostics':model_diagnostics,'train_online_initial':initial,
        'train_online_final':{k:tr[k] for k in ('em','f1')},'train_final_replay':{k:rp[k] for k in ('em','f1')},
        'test':{k:te[k] for k in ('em','f1')},
        'diagnosed_rounds':sum(bool(r['diagnosis']['issues']) for r in rounds),
        'schema_repairs_adopted':sum(r['gate'] is not None and r['gate']['schema_status']=='adopted' for r in rounds),
        'function_repairs_adopted':sum(r['gate'] is not None and r['gate']['function_status']=='adopted' for r in rounds),
        'train_audit':train_audit,'test_audit':test_audit,'model_roles':model_roles(),'frozen_owl_status':logic['status'],
        'raw_inputs_unchanged':True,'shared_linked_entity_pages':selection['shared_linked_entity_page_count'],
        'extraction_size_policy':{'prompt_entities':40,'prompt_facts':100,'hard_graph_size_limit_enforced':False,'model_output_tokens':16000},
        'runtime_audit':{'original_claims':runtime['original_runtime_claims'],'remaining':runtime['remaining_runtime_defects'],
                         'answers_or_scores_changed':runtime['answers_or_scores_changed']}}
    save(EXPERIMENT/'experiment_summary.json',summary)
    pct=lambda n:f'{n*100:.2f}'
    lost=[r['sequence'] for r,t in zip(rounds,train_rows) if r['final']['em']==1 and t['metrics']['em']==0]
    report=['# HybridQA足球35题训练与15题冻结推理实验','',
        'S/F从空开始逐题学习；Schema起草/构图/函数组合与修复/Agent使用DeepSeek，Judge单独使用qwen3.8-flash。本次不引入FIBO。原HybridQA和WikiTables-WithLinks只读，288个原始输入文件摘要再次核对未变。',
        '', '## 流程','',
        '1. 每题以当前问题、上一轮Schema、显式表头、全表行首标签、表格介绍、3行实例和该表全部单元格链接文本起草Schema。3行样例帮助理解结构，不替代完整构图语料。类和关系由模型生成。',
        '2. 导出OWL并用HermiT检查；构图仅输入当前题完整表格、原介绍/章节文字、单元格关联文本及Schema，不输入问题或答案。',
        '3. 用Schema、当前图、问题、此前函数与反馈组合函数；通过原问题的自动槽位抽取和完整函数执行验收。Agent显式看到S及F说明，通过F访问当前实例图，不能直接调用基础算子或查原文。',
        '4. Qwen根据S/G/F、执行轨迹和训练标准答案诊断；每题最多一次S/F联合修复，独立逻辑/绑定/函数/已有回归探针决定采纳。原始失败记录保留。回归探针使用旧图，不能证明重新构图稳定。',
        '构图输入边界：初稿构图不直接接收问题或标准答案；训练修复时会额外接收graph_feedback，它来自基于任务与训练参考的诊断，可提示当前图缺少哪些源事实。这属于训练监督，仍须核对原文证据。该临时反馈没有作为通用抽取规则随S/F冻结，冻结回放不复用原修复图或该题反馈；因此训练图上的成功可能在重构图时丢失。',
        '5. 训练后冻结S和F，重新构建35题训练图进行回放，再逐题构建15题评测图并问答；评测不修改S/F/提示词，标准答案只交给评分。',
        '实现边界：F内部可以组合基础算子，但当前Agent每步只选择函数ID，参数由执行器从原问题抽取；尚不支持把前一步函数结果显式传给下一函数作为参数。因此跨函数的灵活组合仍有限，不能称作原版OAK所有Agent行为的完整复现。训练时只开放当前轮通过执行检查的函数；冻结回放和评测开放最终完整F。',
        '训练因S/F逐题更新而顺序执行；冻结后的回放/评测使用3个独立工作线程，每题拥有自己的源语料、实例图、S/F只读副本、模型客户端和缓存。没有把多题语料或实例图拼接给Agent。',
        '', '## 数据与评价','',
        '训练35题来自原train.json，评测15题来自有答案的dev.json；各自35/15个不同主表页面，跨组主表页面与完整上下文指纹不重复。每表完整保留，未删行/列；候选范围为3—20数据行、2—10列，按足球主题和结构分组抽样，不按答案或模型成绩选题。',
        f"训练/评测仍共享{selection['shared_linked_entity_page_count']}个链接实体页面的背景知识；不是完全实体/文本不相交的划分。15题样本很小，不能据此宣称稳定泛化。",
        '采用作者evaluate_script.py的normalize_answer/compute_exact/compute_f1原函数：小写、去英文标点和a/an/the、合并空格后，计算字符串EM和词重合F1。没有TAT-QA尺度感知评分。',
        '与之前财报实验的题型、上下文数量、文本长度及评分规则均不同，不把两组分数的差异当作单一数据集或单项改动的因果效果。',
        '', '## 结果','', '| 阶段 | 题数 | EM（%） | F1（%） |','|---|---:|---:|---:|',
        f"| 在线训练修复前 | 35 | {pct(initial['em'])} | {pct(initial['f1'])} |",
        f"| 在线训练采纳后 | 35 | {pct(tr['em'])} | {pct(tr['f1'])} |",
        f"| 最终S/F冻结重构图回放 | 35 | {pct(rp['em'])} | {pct(rp['f1'])} |",
        f"| 冻结推理评测 | 15 | {pct(te['em'])} | {pct(te['f1'])} |",'',
        f"最终Schema包含{len(schema['classes'])}类、{len(schema['object_properties'])}个关系、{len(schema['data_properties'])}个数据属性、{len(schema['constraints'])}条约束；冻结函数{len(functions)}个。Schema补丁采纳{summary['schema_repairs_adopted']}轮，函数补丁采纳{summary['function_repairs_adopted']}轮。最终OWL逻辑校验{logic['status']}，逻辑一致不代表覆盖和抽取全部正确。",
        f"有{schema_structure['classes_with_primary_key']}个类声明了身份键，共{schema_structure['named_parent_edges']}条继承边。43条约束全部是max_cardinality（最多几条），没有min_cardinality，单靠这些约束不能保证所需关系被显式抽出。",
        '', '| 图谱组 | 实际出现的类 | 实际出现的关系类型 | 实际出现的数据属性 | 绑定缺失/歧义提示 | 隔离事实 |', '|---|---:|---:|---:|---:|---:|',
        *[f"| {label} | {materialization[sp]['used_classes']} | {materialization[sp]['used_object_properties']} | {materialization[sp]['used_data_properties']} | {materialization[sp]['binding_issues']} | {materialization[sp]['quarantined_facts']} |" for sp,label in [('train','冻结训练图'),('test','评测图')]],
        '', '上述数量是结构/覆盖诊断，不是概念或事实准确率；同一实体可能产生多条绑定提示。未实例化的类也不直接等于错误，因为某份语料可能根本没有对应概念。',
        f"冻结训练回放：{train_audit['outcomes'].get('exact_match',0)}题完全答对，{train_audit['outcomes'].get('abstained',0)}题拒答，{train_audit['outcomes'].get('build_validation_failure',0)}题构图验证失败。评测：{test_audit['outcomes'].get('exact_match',0)}题完全答对，{test_audit['outcomes'].get('abstained',0)}题拒答，{test_audit['outcomes'].get('build_validation_failure',0)}题构图验证失败。",
        f"训练回放空图{train_audit['empty_graphs']}份，测试空图{test_audit['empty_graphs']}份；空图保留错误而不是伪造有效图。提示词建议40实体/100事实，但程序没有强制按该大小截断图：实际训练图最多{materialization['train']['max_entities_per_graph']}实体/{materialization['train']['max_facts_per_graph']}事实，评测图最多{materialization['test']['max_entities_per_graph']}实体/{materialization['test']['max_facts_per_graph']}事实。完整源文不截断；单次抽取覆盖和输出长度仍不稳定，应检查issues/build_feedback/quarantined。",
        f"训练缓存记录了{model_diagnostics['recorded_attempts']}次模型响应尝试，其中{model_diagnostics['output_truncations']}次输出截断、{model_diagnostics['response_validation_failures']}次响应验证未通过。这是尝试数，不是独立失败题数；JSON/长度失败与语义错误分开记录，不能把所有0分都归因于本体理解。",
        f"Qwen原先标记{runtime['original_runtime_claims']}条阻塞性执行器问题；记录与程序证据复核后仍阻塞{runtime['remaining_runtime_defects']}条。审计不改变历史答案或成绩。模型诊断是可复查假设，不能直接当真实根因。",
        '', '## 结果分析','',
        f"在线训练答对的题中，有{len(lost)}题在最终S/F重新构图后失败，题号为{lost}。第7题新图缺少playerNationality，第16题缺少entryHasOpponent，第20题缺少所需女子球队参赛实体，第23题Club名称匹配失败；第27题也未复现。完整轨迹可在下方逐题记录核对。",
        '这说明“某一轮修复图能答对”不等于“修复已经固化为可复用的Schema/函数/抽取规则”。当前回归检查主要用旧图执行函数，未在每次采纳前重建旧图；训练中的临时graph_feedback也不会随最终S/F自动复现。',
        f"15题评测中，{test_audit['empty_graphs']}题构图验证失败；另外13题有非空图，但Agent全部按函数说明直接拒答，没有调用任何函数。这表明当前冻结F的覆盖/选择层就已止步，不能仅凭这些拒答判断图里是否存在答案。",
        '例如测试第1题要求“按俱乐部成立日期找到球员，再找转入球队”，冻结F没有覆盖这条链。已有函数多对应某种具体查询，无法自由替换筛选属性或衔接前后函数结果，主题统一仍不足以解决复用问题。',
        '此外，完整语料含大量链接段落，单次整段构图加上输出长度限制，未能稳定覆盖所需事实；提示词的40实体/100事实只是软建议，并非硬保证。一些年份/表名专属类也增加了Schema复杂度。下一轮优先做分块构图与链接实体合并、将图修复固化、用重新构图回放验收S/F，再改进函数参数化与跨函数结果绑定。继续单纯扩大训练题数不是当前首选。',
        '当前15题已经完成评测并分析过。若后续据此修改模型或规则，应另留新的评测题，保留本次0分基线。',
        '', '## 产物位置','', '| 内容 | 路径 |','|---|---|']
    paths=[('训练/评测数据与字段说明',PREPARED/'README_zh.md'),('最终Schema',frozen/'schema.json'),('对应OWL',frozen/'schema.owl'),
        ('冻结函数F',frozen/'functions.json'),('训练最终图',EXPERIMENT/'graphs/train_final.json'),
        ('训练逐轮图',EXPERIMENT/'graphs/train_online.json'),('评测图',EXPERIMENT/'graphs/test_final.json'),
        ('训练Cypher',EXPERIMENT/'cypher/train/all_graphs.cypher'),('评测Cypher',EXPERIMENT/'cypher/test/all_graphs.cypher'),
        ('训练期间原图Cypher',EXPERIMENT/'cypher/train_online/all_graphs.cypher'),
        ('逐轮修复与标准答案',EXPERIMENT/'training_rounds.json'),('冻结回放/评测逐题得分',EXPERIMENT/'question_results.json'),
        ('训练轨迹',training/'questions'),('回放轨迹',replay/'questions'),('评测轨迹',test/'questions'),
        ('运行时诊断复核',training/'runtime_incident_audit.json')]
    report += ['| '+label+' | '+link(path)+' |' for label,path in paths]
    for title,rows in [('训练冻结回放',train_rows),('评测',test_rows)]:
        report+=['','## '+title+'逐题','', '| 序号 | 问题 | 标准答案 | 模型答案 | EM | F1 | 停止原因 |','|---|---|---|---|---:|---:|---|']
        for r in rows:
            report.append('| '+' | '.join(str(v).replace('|','/').replace('\n',' ') for v in [r['sequence'],r['question'],r['gold_answer'],human(r['prediction']),r['metrics']['em'],r['metrics']['f1'],r['stop_reason'] or '已提交函数结果'])+' |')
    report+=['','## 文件字段说明','',
        '- frozen/schema.json：classes实体类型、object_properties关系、data_properties字面量属性、constraints约束；schema.owl是对应导出；functions.json列parameters参数/槽位、steps算子组合、output_step返回步骤、schema_dependencies依赖。',
        '- graphs/*_final.json：schema_sha256锁定最终S，graphs包含sequence/question_id/context_id定位题目，entities节点、object_facts关系、data_facts属性，unit倍率与evidence原文证据。train_online.json各图使用当轮S，不全是最终S。',
        '- 每题agent_trace.json：events每步action/函数结果或错误，S/F摘要，request_key关联模型记录；answer最终答案、support事实证据、abstained是否拒答、reason停止原因。result.json记录问题与metrics.em/f1。',
        '- training_rounds.json：question/gold_answer便于比较；initial/final为修复前/采纳后答案和得分，diagnosis为Qwen问题分类，gate为独立验收决定，repair_error为修复失败。',
        '- question_results.json：train_final_replay/test两组；question原问题，gold_answer标准答案，prediction模型答案，metrics分数，outcome结果分类，stop_reason拒答原因，execution_errors执行错误，graph/cypher对应文件。',
        '- audit.json验证每步S/F摘要、动作范围、答案取自函数及证据属于当前语料；passed表示协议检查通过，不表示答题正确。runtime_incident_audit.json保留原诊断original、复核reassessment、程序证据proofs和是否改过历史答案/分数。',
        '- payment_interruption.json是第34题遇HTTP402时的历史记录：stage说明中断步骤，completed/pending_sequence记录检查点，schema/functions摘要用于确认旧结果不变；用户处理计费后已从34恢复，不代表当前仍中断。implementation_revisions/保存两次Judge字段格式说明工程调整前的manifest，原评分和证据校验规则未放宽。prepared/validation.json记录数据准备时点，不是实时训练状态。',
        '- Cypher将entities转节点、object_facts转边、data_facts转节点属性；graph_id例如hybridqafootballv1:train:q001，区分每题。合并文件仅用于展示，Agent不查询合并图；没有自动写入Neo4j。',
        '- manifest.json锁定S/F和代码/提示词摘要、角色、数据选择版本；parallel_workers为冻结阶段并行题数，cache_policy说明每题独立缓存，runner_sha256锁定并行驱动。experiment_summary.json汇总规模、各阶段成绩、修复采纳、原文件完整性和检查结果。cache目录只保存请求/响应及用量，不保存密钥。',
        '', '新代码仅用于此HybridQA实验：run_hybridqa_function_v1.py为顺序训练驱动，run_hybridqa_frozen_v1.py为冻结回放/评测驱动，experiment_data_hybridqa_v1.py为数据/评分/角色配置，source_units_hybridqa_v1.py及独立提示词用于一般足球表文单位与绑定；旧TAT-QA实验不覆盖。']
    (EXPERIMENT/'report_zh.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('train_audit','test_audit','model_roles')},ensure_ascii=True,indent=2))


if __name__=='__main__':run()

