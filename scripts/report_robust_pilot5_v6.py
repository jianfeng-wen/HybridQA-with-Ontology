"""Summarize v6 rerun and compare its unchanged five-question selection with v5."""
from collections import Counter
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from experiment_data_hybridqa_v1 import ROOT,PREPARED,read,sha


def optional(path,default):return read(path) if path.exists() else default


def main():
    out=ROOT/'outputs/hybridqa_football_robust_v6/pilot5';train=out/'train'
    summary=read(train/'summary.json')
    if summary['status']!='completed' or summary['completed']!=5:raise ValueError('Five training rounds are not complete')
    questions=[read(train/'questions'/f'{i:03d}'/'input.json')['question'] for i in range(1,6)]
    gold={r['id']:r['reference'] for r in [__import__('json').loads(line) for line in (out/'selected/gold.jsonl').read_text(encoding='utf-8').splitlines()]}
    results=[];aggregate=[]
    for i,q in enumerate(questions,1):
        folder=train/'questions'/f'{i:03d}';result=read(folder/'result.json')
        graph=read(folder/'graph_adopted.json');schema=read(folder/'schema_adopted.json');functions=read(folder/'functions_adopted.json')
        stages={}
        for name in ('initial','candidate'):
            stage=folder/name
            if not stage.exists():continue
            tests=optional(stage/'function_tests.json',{}).get('tests',[])
            if any('semantic_metrics' in t or 'semantic_status' in t for t in tests):raise ValueError('Function tests contain task scoring')
            catalog=optional(stage/'catalog_validation.json',{})
            stages[name]={'candidate_functions':len(optional(stage/'function_candidates.json',[])),
                'validated_functions':len(optional(stage/'functions.json',[])),
                'execution_tests':dict(Counter(t['status'] for t in tests)),
                'accepted_upsert_ids':catalog.get('accepted_upsert_ids',[]),'pending_upsert_ids':catalog.get('pending_upsert_ids',[]),
                'proposal_error':catalog.get('proposal_error'),
                'stage_error':optional(stage/'stage_error.json',None),
                'agent_reason':optional(stage/'agent_trace.json',{}).get('reason')}
        r={'sequence':i,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
           'gold':gold[q['id']]['answer_text'],'initial':result['initial'],'final':result['final'],
           'committed_functions':len(functions),'helpers':sum(not f['answer_ready'] for f in functions),
           'schema_counts':{k:len(v) for k,v in schema.items()},
           'graph_counts':{k:len(graph.get(k,[])) for k in ('entities','object_facts','data_facts')},
           'graph_constraint_issues':len(graph.get('constraint_issues',[])),
           'unit_resolution_counts':dict(Counter(x['code'] for x in graph.get('unit_resolution_issues',[]))),
           'program_generated_ids':len(graph.get('identity_normalization',{}).get('id_map',[])),
           'graph_issues':graph.get('issues',[]),'stages':stages,
           'diagnosis':read(folder/'diagnosis.json')['summary'],'issue_categories':result['issue_categories'],
           'draft_error':optional(folder/'draft_error.json',None),
           'repair_error':optional(folder/'repair_error.json',None),'runtime_blockers':result['runtime_blockers'],
           'folder':str(folder)}
        results.append(r);aggregate.append({'context_id':q['context_id'],'question_id':q['id'],
            'schema_sha256':s.digest(schema),'schema_path':str(folder/'schema_adopted.json'),**graph})
    final_schema=read(train/'schema_final.json');final_functions=read(train/'functions_final.json')
    info=read(out/'pilot_info.json');code=info['implementation']['code_sha256']
    changed=[p for p,h in code.items() if sha(ROOT/p)!=h]
    raw=read(PREPARED/'selection_manifest.json')['raw_inputs_sha256'];raw_changed=[p for p,h in raw.items() if sha(Path(p))!=h]
    if raw_changed:raise ValueError('Original data changed')
    metrics={phase:{m:sum(r[phase][m] for r in results)/5 for m in ('em','f1')} for phase in ('initial','final')}
    report={'scope':'Five sequential training questions, one context per round; no held-out test or final-schema rebuild',
        'metrics':metrics,'questions':results,'final_schema_counts':{k:len(v) for k,v in final_schema.items()},
        'constraint_kinds':dict(Counter(c['kind'] for c in final_schema['constraints'])),
        'functions':len(final_functions),'helpers':sum(not f['answer_ready'] for f in final_functions),
        'freeze_ready':summary['freeze_ready'],'runtime_incidents':summary['runtime_incidents'],
        'code_changed_during_run':changed,'raw_inputs_verified':len(raw),'raw_inputs_unchanged':True,
        'function_admission':'execution_only','data_cube_enabled':False}
    s.save(out/'pilot_results.json',report);s.save(out/'graphs.json',aggregate)
    def fmt(answer):
        if answer is None:return '拒答/无答案'
        return str(answer['value']).replace('|','/').replace('\n',' ')
    lines=['# 前5道训练题实验结果','',
        '使用原训练集第1—5题，按原顺序从空Schema、空F训练，每题最多一次联合修复。DeepSeek负责建模、构图、组合和Agent，Qwen负责Judge。不使用Data Cube。',
        '', '| 阶段 | EM | F1 |','|---|---:|---:|']
    for phase,label in [('initial','每题修复前'),('final','每题最终采纳后')]:lines.append(f"| {label} | {metrics[phase]['em']*100:.2f}% | {metrics[phase]['f1']*100:.2f}% |")
    lines+=['','| 题号 | 标准答案 | 修复前答案 | 最终答案 | 最终EM | 最终F1 | 累计F |','|---|---|---|---|---:|---:|---:|']
    for r in results:lines.append(f"| {r['sequence']} | {r['gold'].replace('|','/')} | {fmt(r['initial']['answer'])} | {fmt(r['final']['answer'])} | {r['final']['em']:.2f} | {r['final']['f1']:.2f} | {r['committed_functions']} |")
    counts=report['final_schema_counts']
    lines+=['',f"最终Schema：{counts['classes']}个类、{counts['object_properties']}个对象属性、{counts['data_properties']}个数据属性、{counts['constraints']}条约束。最终F={report['functions']}，其中辅助函数={report['helpers']}。",
        '',f"冻结就绪标记为{report['freeze_ready']}；原始运行时诊断保留，不能忽略真实执行错误。代码变动记录：{changed}。原始{len(raw)}份文件摘要一致。",
        '', '## 逐题说明']
    categories={'schema':'本体结构','graph':'实例图抽取','function_coverage':'函数覆盖','function':'函数逻辑',
                'slots':'参数提取','executor':'执行接口','answer_output':'答案输出'}
    for r in results:
        lines+=['',f"### 第{r['sequence']}题",'',r['question'],'',f"标准答案：{r['gold']}",
            f"最终答案：{fmt(r['final']['answer'])}",
            'Judge定位：'+'、'.join(categories.get(c,c) for c in r['issue_categories'])+'。',
            f"实例图包含{r['graph_counts']['entities']}个实体、{r['graph_counts']['object_facts']}条关系、{r['graph_counts']['data_facts']}条属性事实；约束诊断{r['graph_constraint_issues']}条。"]
        for stage,value in r['stages'].items():
            lines.append(f"- {'初始' if stage=='initial' else '修复候选'}阶段：候选{value['candidate_functions']}个，验证目录{value['validated_functions']}个；执行测试{value['execution_tests']}。")
            if value['stage_error']:lines.append('  执行中断：'+str(value['stage_error'].get('detail',''))[:350])
            if value['pending_upsert_ids']:lines.append('  未通过执行验证的候选：'+', '.join(value['pending_upsert_ids']))
            if value['agent_reason']:lines.append('  Agent停止原因：'+str(value['agent_reason'])[:200])
        if r['draft_error']:lines.append('Schema起草未通过：'+str(r['draft_error'].get('detail',''))[:350])
        if r['repair_error']:lines.append('修复未完成原因：'+str(r['repair_error'])[:400])
    lines+=['','## 如何看这些结果','',
        '这是训练过程中的在线成绩，不是独立测试集成绩，也不是最终冻结Schema重构全部训练图后的成绩。5题样本不能说明泛化水平。',
        '函数执行成功后即可进入F；EM/F1只评价Agent的最终答案。通过执行测试不等于函数语义正确，错误由Eval/Judge诊断。',
        '', '## 本次主要发现','',
        '单位、需求映射及编号的改动已经用旧失败原始响应独立回归；本报告另给出相同前5题的新训练结果。结构阻塞解除不保证整题回答正确，函数合成、槽位和语义覆盖仍可能失败。',
        '', '## 产物与字段','',
        '- selected/sources.jsonl、questions.jsonl、gold.jsonl：本次5题输入副本，沿用原有语料、问题和独立标准答案结构。',
        '- train/schema_final.json、schema_final.owl：第5题结束时的累计Schema及OWL。',
        '- train/functions_final.json：最终执行验证目录F。',
        '- graphs.json：五题各自的采纳图；每项记录schema_path/schema_sha256，必须与该题当轮Schema配套，不代表都已按最终Schema重构。',
        '- train/questions/001—005：逐题需求、Schema、图、函数测试、轨迹、Eval、Judge与修复记录。',
        '- pilot_results.json：metrics是前后平均EM/F1；questions是逐题标准答案、预测、图规模、执行测试和诊断；final_schema_counts/constraint_kinds/functions/helpers是最终规模；freeze_ready/runtime_incidents是原始运行状态；code_changed_during_run及raw_inputs_verified/raw_inputs_unchanged是复核信息。',
        '- graphs.json新增question_id/context_id/schema_path/schema_sha256用于定位问题、语料和对应Schema，其余实体及事实字段沿用原定义。',
        '- pilot_info.json：indices抽题顺序、初始S/F、执行验收策略、模型角色、输入文件摘要和代码协议；implementation_snapshot保存运行版本。']
    lines+=['- final_schema_logical_validation.json：最终OWL的真实HermiT结果，status/consistent/unsatisfiable_classes与stdout/stderr分别表示状态、一致性、不可满足类和原始输出。',
        '- artifact_validation.json：graph_checks逐题记录图的来源、Schema摘要、实体数、保留事实的证据/类型检查及empty空图标记；空图仍表示构图失败，不能当作完整性通过。']
    (out/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print('Robust-v6 Pilot5 results:',metrics,'F=',len(final_functions),'helpers=',report['helpers'])


if __name__=='__main__':main()
