"""Describe actual completed artifacts without treating missing results as zero."""
import argparse
from collections import Counter
from pathlib import Path
from run_sequential_schema_v2 import ROOT, read
from fibo_hybridqa.sequential_schema_v2 import save
from fibo_hybridqa.oak_runtime import PUBLIC


def traces(folder):
    records=[]
    for f in sorted((folder/'questions').glob('*/agent_trace.json')): records.append(read(f))
    return records


def runtime_stats(folder):
    records=traces(folder)
    normal=[r for r in records if r.get('reason')!='inference_execution_error']
    counts=Counter(e['action']['action'] for r in records for e in r['events'])
    return {'n':len(records),'mean_steps':sum(len(r['events']) for r in records)/len(records) if records else None,
            'budget_exhausted':sum(r.get('reason')=='turn_budget_exhausted' for r in records),
            'repeat_stopped':sum(r.get('reason')=='repeated_action_no_progress' for r in records),
            'execution_error_stopped':sum(r.get('reason')=='consecutive_execution_errors' for r in records),
            'pipeline_execution_errors':sum(r.get('reason')=='inference_execution_error' for r in records),
            'mean_steps_excluding_pipeline_errors':sum(len(r['events']) for r in normal)/len(normal) if normal else None,
            'abstained':sum(r.get('abstained',False) for r in records),
            'answered':sum(r.get('answer') is not None for r in records),'actions':dict(counts)}


def report():
    train=ROOT/'outputs/sequential_schema_35_oak_v3'
    test=ROOT/'outputs/frozen_sequential_15_v3_full'
    old=ROOT/'outputs/frozen_sequential_15_v1'
    training=read(train/'summary.json') if (train/'summary.json').exists() else None
    inference=read(test/'summary.json') if (test/'summary.json').exists() else None
    baseline=read(old/'summary.json')
    schema=read(train/'schema_final.json') if (train/'schema_final.json').exists() else None
    functions=read(train/'functions_final.json') if (train/'functions_final.json').exists() else []
    old_stats=runtime_stats(old);new_stats=runtime_stats(test)
    quality={'schema_counts':{k:len(v) for k,v in schema.items()} if schema else None,
             'subclass_edges':sum(len(c['parents']) for c in schema['classes']) if schema else None,
             'comparison_path_properties':[p['id'] for p in schema['data_properties'] if p['period_path'] and p['comparison_keys']] if schema else [],
             'function_count':len(functions),'functions_using_real_oak':sum(any(st['operator'] in PUBLIC for st in f['steps']) for f in functions),
             'step_operators':dict(Counter(st['operator'] for f in functions for st in f['steps']))}
    output={'training_completed':training['questions_completed'] if training else 0,
            'training':training,'implementation_compatibility_fixes':read(train/'implementation_lock_history.json') if (train/'implementation_lock_history.json').exists() else [],'inference_completed':inference['completed_questions'] if inference else 0,
            'old_test':{'em':baseline['em'],'f1':baseline['f1'],'runtime':old_stats},
            'new_test':{'em':inference['em'] if inference else None,'f1':inference['f1'] if inference else None,'runtime':new_stats},
            'structural_indicators':quality,
            'limitations':['Previously used test15 is a development regression set, not new held-out evidence.',
                           'Multiple components changed; no single-factor causal attribution.',
                           'Counts/OWL consistency and training feedback are not independent ontology semantic accuracy.',
                           'Historical gate replays correct function probes, not all earlier source rebuilds and agents.']}
    dest=ROOT/'outputs/oak_retrain_35_15_v3'
    save(dest/'summary.json',output)
    def pct(value):return '待完成' if value is None else f'{value*100:.2f}%'
    lines=['# OAK 算子接入与联合修复结果','',
           '原35题顺序训练、原15题冻结回归。新Schema和函数从空开始；不采用FIBO。旧结果保留。','',
           f"训练完成 {output['training_completed']}/35；冻结回归完成 {output['inference_completed']}/15。",'',
           '| 原15题回归 | EM | F1 | 构图校验失败 | 步数耗尽 |',
           '|---|---:|---:|---:|---:|',
           f"| v1 上一版自主Schema | {pct(baseline['em'])} | {pct(baseline['f1'])} | {old_stats['pipeline_execution_errors']} | {old_stats['budget_exhausted']} |",
           f"| v3 本次完整重训 | {pct(output['new_test']['em'])} | {pct(output['new_test']['f1'])} | {new_stats['pipeline_execution_errors']} | {new_stats['budget_exhausted'] if new_stats['n']==15 else '待完成'} |",'',
           'v2 同时接入实际本地OAK算子、函数内图查询/遍历、来源单位绑定、变量绑定、错误停止、Schema跨期比较路径和训练修复门禁。上述对比不能单独归因于某一项。',
           '若停止原因是重复动作或连续执行错误，只代表程序及时停止；不能把它当作已经证明的业务拒答。','']
    if training:
        lines += ['## 训练和本体检查','',
                  f"目前在线初始 EM/F1：{pct(training['initial']['em'])}/{pct(training['initial']['f1'])}；修复后：{pct(training['final']['em'])}/{pct(training['final']['f1'])}。",'',
                  f"Schema结构：{quality['schema_counts']}；继承边 {quality['subclass_edges']}。",
                  f"含跨期口径路径的属性：{', '.join(quality['comparison_path_properties']) or '无，仍是覆盖缺口'}。",
                  f"函数 {quality['function_count']} 个，其中 {quality['functions_using_real_oak']} 个实际组合本地OAK图算子。",'',
                  '运行中修过证据校验范围、金额缩写、报错信息和百分数标量兼容性；历史记录在训练目录implementation_lock_history.json，验证规则修正未按题号修改答案。',
                  '训练分数是在逐题变化的Schema/函数上得到，不是最终冻结版本对训练集的统一重放。类数、函数数或HermiT通过也不等于语义准确率。','']
    lines += ['## 文件','',
              '- 训练：`outputs/sequential_schema_35_oak_v3/`，最终本体为schema_final.json/schema_final.owl，函数为functions_final.json。',
              '- 冻结回归：`outputs/frozen_sequential_15_v3_full/`，每题graph.json和agent_trace.json分别保存图谱和推理过程。',
              '- 字段与改动：`docs/oak_runtime_v2_zh.md`。',
              '- 本目录summary.json保存进度、指标、运行统计、结构指标和局限；未完成的总体指标保持null。','',
              '原15题已参与过开发，应继续用从未参与开发的新测试集验证泛化。本次没有独立人工本体金标。']
    (dest/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return output


if __name__=='__main__':
    r=report();print({'training_completed':r['training_completed'],'inference_completed':r['inference_completed'],
                      'new_test':r['new_test']})
