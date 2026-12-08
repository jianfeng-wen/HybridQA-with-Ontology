"""Re-score and audit frozen15 without any model calls or kernel changes."""
import argparse
from collections import Counter, defaultdict
import importlib
import json
from pathlib import Path
import sys

from fibo_hybridqa.sequential_schema import digest, check_graph, source_material, save
from run_frozen_sequential_15 import ROOT, TRAIN, GOLD, read, sha, score


def audit(output):
    manifest=read(output/'manifest.json')
    schema,functions=read(output/'schema_frozen.json'),read(output/'functions_frozen.json')
    questions=list(map(json.loads,(output/'inputs/questions.jsonl').read_text(encoding='utf-8').splitlines()))
    sources={s['context_id']:s for s in map(json.loads,(output/'inputs/sources.jsonl').read_text(encoding='utf-8').splitlines())}
    raw={x['table']['uid']:x for x in read(GOLD)}
    references={}
    for spec in read(ROOT/'configs/six_arm_35_15.json')['inference']:
        for item in spec['questions']:
            row,=[q for q in raw[spec['uid']]['questions'] if q['order']==item['order']]
            references[item['id']]={'record':row,'stratum':item['stratum'],'kind':'original_tatqa'}
    sys.path.insert(0,str(GOLD.parents[1]));metric=importlib.import_module('tatqa_metric')
    rows,checks,actions=[],[],Counter()
    for number,q in enumerate(questions,1):
        folder=output/'questions'/f'{number:03d}'
        r,trace,graph=read(folder/'result.json'),read(folder/'agent_trace.json'),read(folder/'graph.json')
        checked=check_graph({k:graph[k] for k in ('entities','object_facts','data_facts','issues')},schema,source_material(sources[q['context_id']]))
        again=score(trace,references[q['id']],metric)
        checks.append({'question_id':q['id'], 'identity_matches':r['question_id']==q['id'] and r['context_id']==q['context_id'],
                       'schema_matches':r['schema_sha256']==graph['schema_sha256']==manifest['schema_sha256'],
                       'functions_match':r['functions_sha256']==manifest['functions_sha256'],
                       'graph_context_matches':graph['context_id']==q['context_id'],
                       'score_reproduced':all(abs(again[k]-r['metrics'][k])<1e-9 for k in ('em','f1'))})
        action_counts=Counter(e['action']['action'] for e in trace['events']);actions.update(action_counts)
        errors=[e['observation']['error'] for e in trace['events'] if isinstance(e.get('observation'),dict) and 'error' in e['observation']]
        rows.append({'id':q['id'],'question':q['question'],'context_id':q['context_id'],'stratum':references[q['id']]['stratum'],
                     'em':again['em'],'f1':again['f1'],'prediction':trace.get('answer'),
                     'reference_answer':references[q['id']]['record']['answer'],'reference_scale':references[q['id']]['record'].get('scale',''),
                     'graph_facts':len(checked['object_facts'])+len(checked['data_facts']),
                     'quarantined':len(graph.get('quarantined',[])),'turns':len(trace['events']),
                     'function_calls':action_counts['call_function'],'reason':trace.get('reason'),
                     'abstained':trace.get('abstained',False),'tool_errors':errors})
    originals={p:sha(ROOT/p)==h for p,h in manifest['input_hashes'].items()}
    frozen_checks={'schema_copy_unchanged':digest(schema)==manifest['schema_sha256'],
                   'functions_copy_unchanged':digest(functions)==manifest['functions_sha256'],
                   'gold_unchanged':sha(GOLD)==manifest['gold_sha256'],
                   'original_inputs_unchanged':all(originals.values()),
                   'prompt_files_unchanged':all(sha(ROOT/'prompts/sequential_schema'/f'{k}.md')==v for k,v in manifest['prompt_hashes'].items())}
    groups={}
    for group in sorted({r['stratum'] for r in rows}):
        selected=[r for r in rows if r['stratum']==group]
        groups[group]={'n':len(selected),'em':sum(r['em'] for r in selected)/len(selected),'f1':sum(r['f1'] for r in selected)/len(selected)}
    passed=len(rows)==15 and all(frozen_checks.values()) and all(all(v for k,v in row.items() if k!='question_id') for row in checks)
    report={'passed':passed,'n':len(rows),'em':sum(r['em'] for r in rows)/15,'f1':sum(r['f1'] for r in rows)/15,
            'frozen_checks':frozen_checks,'case_checks':checks,'groups':groups,'actions':dict(actions),
            'cases_using_functions':sum(r['function_calls']>0 for r in rows),
            'abstentions':sum(r['abstained'] for r in rows),
            'turn_budget_exhausted':sum(r['reason']=='turn_budget_exhausted' for r in rows),
            'rows':rows,
            'limitations':['Previously used test/development15; not a pristine new benchmark.',
                           'Frozen Build/ReAct protocol; this implementation retains a question-conditioned fact extractor.',
                           '20-step inference versus five-step online training; not a controlled refinement ablation.',
                           'No test-time S/F update or new function synthesis; runtime execution alone does not prove semantic function suitability.']}
    save(output/'audit_report.json',report)
    def safe(x):return str(x).replace('|','/').replace('\n',' ')
    lines=['# 原15题冻结推理结果','',
           '训练后的Schema和50个已通过训练执行测试的函数固定。测试逐题新构图，ReAct最多20步，无Draft/Compose/Judge/repair，无新FIBO映射。','',
           '| 题数 | EM | F1 |','|---:|---:|---:|',f"| 15 | {report['em']*100:.2f}% | {report['f1']*100:.2f}% |",'',
           f"使用学习函数的题数：{report['cases_using_functions']}/15；拒答：{report['abstentions']}；步数耗尽：{report['turn_budget_exhausted']}。",'',
           '| 分组 | 题数 | EM | F1 |','|---|---:|---:|---:|']
    for name,g in groups.items():lines.append(f"| {name} | {g['n']} | {g['em']*100:.2f}% | {g['f1']*100:.2f}% |")
    lines+=['','## 逐题结果','','标准答案按原始数值与单位列出；预测被要求使用基本单位。','',
            '| 题号 | 问题ID | 预测 | 原标准答案及单位 | EM | F1 | 函数调用 | 状态 |','|---:|---|---|---|---:|---:|---:|---|']
    for i,r in enumerate(rows,1):
        reference=str(r['reference_answer'])+' '+r['reference_scale']
        lines.append('| '+' | '.join(safe(x) for x in [i,r['id'],r['prediction'],reference,r['em'],r['f1'],r['function_calls'],r['reason'] or ('abstained' if r['abstained'] else 'finished')])+' |')
    lines+=['','## 检查和解释范围','',
            '原训练文件、冻结副本、评分原数据与提示词哈希均核对；逐题图谱仅使用对应上下文，评分通过官方脚本重算。检查通过：'+str(passed)+'。','',
            '这一版采用OAK式冻结流程，但构图器仍按当前问题筛选相关事实，函数执行使用本项目的受限解释器；不能称为原论文所有实现细节的逐行复现。',
            '这是之前用过的15题，且步数预算与训练不同；不要将它和在线训练分数当作严格消融对照。']
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print({k:v for k,v in report.items() if k not in {'rows','case_checks','limitations'}})
    if not passed:raise ValueError('Frozen evaluation audit failed')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'outputs/frozen_sequential_15_v1')
    audit(parser.parse_args().output)
