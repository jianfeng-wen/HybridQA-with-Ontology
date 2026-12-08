"""Frozen OAK-style inference: Build(S*, Cq), then ReAct(q,S*,Gq,F*).

No test-time Draft, Compose, Judge, repair, FIBO mapping, or old graph reuse.
"""
import argparse
from collections import Counter
import importlib
import json
from pathlib import Path
import sys

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.sequential_schema import (InstanceGraph, digest, save, source_material,
    quarantine_graph, invoke, export_graph, run_agent, patch_functions)
from run_sequential_schema import ROOT, score, read, sha

TRAIN = ROOT/'outputs/sequential_schema_35_v1'
TEST = ROOT/'outputs/six_arm_35_15/prepared/inference'
GOLD = Path('D:/研究生/知识图谱/数据集/TAT-QA/dataset_raw/tatqa_dataset_test_gold.json')


def eligible_functions(training, final_functions):
    passed = {}
    for path in sorted((training/'questions').glob('*/*/function_tests.json')):
        definitions = {f['id']: f for f in read(path.parent/'functions.json')}
        for result in read(path)['tests']:
            if result['status'] == 'passed':
                passed.setdefault(digest(definitions[result['function_id']]), []).append(str(path.relative_to(ROOT)))
    eligibility = [{'function_id': f['id'], 'definition_sha256': digest(f),
                    'eligible': digest(f) in passed, 'passed_training_test_files': passed.get(digest(f), [])}
                   for f in final_functions]
    return [f for f in final_functions if digest(f) in passed], eligibility


def table_digest(source):
    return digest([(c['row'], c['column'], c['raw_text']) for c in source['table']['cells']])


def prepare(output, max_turns):
    schema = read(TRAIN/'schema_final.json')
    library = read(TRAIN/'functions_final.json')
    functions, eligibility = eligible_functions(TRAIN, library)
    sources = list(map(json.loads, (TEST/'sources.jsonl').read_text(encoding='utf-8').splitlines()))
    questions = list(map(json.loads, (TEST/'questions.jsonl').read_text(encoding='utf-8').splitlines()))
    train_sources = list(map(json.loads, (ROOT/'outputs/six_arm_35_15/prepared/train/sources.jsonl').read_text(encoding='utf-8').splitlines()))
    if len(questions) != 15 or len(sources) != 15:
        raise ValueError('Expected exactly previous15 questions/contexts')
    if {s['context_id'] for s in sources} & {s['context_id'] for s in train_sources} or {table_digest(s) for s in sources} & {table_digest(s) for s in train_sources}:
        raise ValueError('Training/test context overlap')
    material = {}
    for s in train_sources: material.update(source_material(s))
    patch_functions([], {'upsert':functions, 'rationale':'verify frozen signatures only'}, schema, material)
    manifest = {'version':'frozen-sequential-15-v1', 'expected_questions':15, 'max_agent_turns':max_turns,
                'protocol':'Freeze S/F; build fresh graph from each question/source; ReAct; official scoring only.',
                'schema_sha256':digest(schema), 'functions_sha256':digest(functions),
                'source_function_count':len(library), 'frozen_function_count':len(functions),
                'excluded_functions':[x['function_id'] for x in eligibility if not x['eligible']],
                'function_selection':'Exact final definition must have passed a recorded training-graph execution test.',
                'test_time_updates':False, 'test_time_function_synthesis':False, 'fibo_mapping_used':False,
                'input_hashes':{str(p.relative_to(ROOT)).replace('\\','/'):sha(p) for p in
                    (TRAIN/'schema_final.json', TRAIN/'functions_final.json', TEST/'sources.jsonl', TEST/'questions.jsonl', ROOT/'configs/six_arm_35_15.json')},
                'gold_sha256':sha(GOLD), 'prompt_hashes':{name:sha(ROOT/'prompts/sequential_schema'/f'{name}.md') for name in ('build','agent')},
                'limitations':['Previously used development/test15, not a new independent benchmark.',
                               '20-step default differs from the five-step training pilot; not a single-factor comparison.',
                               'Training execution tests do not establish semantic correctness of frozen functions.']}
    output.mkdir(parents=True, exist_ok=True)
    if (output/'manifest.json').exists() and read(output/'manifest.json') != manifest:
        raise ValueError('Frozen protocol or resources changed; use fresh output')
    save(output/'manifest.json', manifest)
    save(output/'schema_frozen.json', schema)
    save(output/'functions_frozen.json', functions)
    save(output/'function_eligibility.json', eligibility)
    for name in ('sources.jsonl','questions.jsonl'):
        dest=output/'inputs'/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((TEST/name).read_bytes())
    return manifest


def summarize(output, manifest, blocked=None):
    results=[read(p) for p in sorted((output/'questions').glob('*/result.json'))]
    complete=len(results)==15
    summary={'status':'completed' if complete else ('blocked' if blocked else 'prepared_or_running'),
             'expected_questions':15,'completed_questions':len(results),'em':sum(r['metrics']['em'] for r in results)/15 if complete else None,
             'f1':sum(r['metrics']['f1'] for r in results)/15 if complete else None,
             'blocked_reason':blocked,'schema_frozen':True,'functions_frozen':True,
             'test_time_kernel_changes':False,'frozen_function_count':manifest['frozen_function_count'],
             'results':results}
    save(output/'summary.json',summary)
    lines=['# 冻结本体与函数：原15题测试', '',
           '协议：冻结训练Schema和函数；每题用自身完整语料重新构图；ReAct调用既有函数；不在测试时合成/修复内核。',
           f"已完成 {len(results)}/15 题；可用冻结函数 {manifest['frozen_function_count']} 个。", '',
           '整体EM/F1：'+(f"{summary['em']*100:.2f}% / {summary['f1']*100:.2f}%" if complete else '尚无完整15题结果，不将缺失结果记作0分。')]
    if blocked: lines+=['', '中断原因：'+str(blocked)]
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return summary


def run(output, manifest):
    schema, functions=read(output/'schema_frozen.json'),read(output/'functions_frozen.json')
    sources={s['context_id']:s for s in map(json.loads,(output/'inputs/sources.jsonl').read_text(encoding='utf-8').splitlines())}
    questions=list(map(json.loads,(output/'inputs/questions.jsonl').read_text(encoding='utf-8').splitlines()))
    raw={s['table']['uid']:s for s in read(GOLD)}
    refs={}
    for spec in read(ROOT/'configs/six_arm_35_15.json')['inference']:
        for item in spec['questions']:
            q,=[q for q in raw[spec['uid']]['questions'] if q['order']==item['order']]
            refs[item['id']]={'kind':'original_tatqa','record':q}
    sys.path.insert(0,str(GOLD.parents[1]));metric=importlib.import_module('tatqa_metric')
    client=ModelClient(dotenv_values(ROOT/'.env'))
    try:
        for number,q in enumerate(questions,1):
            folder=output/'questions'/f'{number:03d}'
            if (folder/'result.json').exists(): continue
            source=sources[q['context_id']]
            print(f"TEST {number}/15 {q['id']}",flush=True)
            graph,key=invoke(client,(ROOT/'prompts/sequential_schema/build.md').read_text(encoding='utf-8'),
                {'question':q['question'],'source':source,'schema':schema},InstanceGraph,
                lambda v:quarantine_graph(v,schema,source_material(source)),output/'cache')
            save(folder/'graph.json',{'context_id':q['context_id'],'schema_sha256':digest(schema),'request_key':key,**graph})
            export_graph(schema,graph,folder/'graph.ttl')
            trace=run_agent(client,(ROOT/'prompts/sequential_schema/agent.md').read_text(encoding='utf-8'),
                q['question'],schema,graph,output/'cache',max_turns=manifest['max_agent_turns'],functions=functions)
            save(folder/'agent_trace.json',trace)
            metrics=score(trace,refs[q['id']],metric)
            if digest(schema)!=manifest['schema_sha256'] or digest(functions)!=manifest['functions_sha256']:
                raise ValueError('Test-time kernel mutation detected')
            save(folder/'result.json',{'question_id':q['id'],'context_id':q['context_id'],'metrics':metrics,
                'schema_sha256':digest(schema),'functions_sha256':digest(functions),
                'graph_facts':len(graph['object_facts'])+len(graph['data_facts']),
                'quarantined':len(graph.get('quarantined',[])),
                'actions':dict(Counter(e['action']['action'] for e in trace['events']))})
            summarize(output,manifest)
    except Exception as exc:
        status=getattr(getattr(exc,'response',None),'status_code',None)
        summarize(output,manifest,{'error_type':type(exc).__name__,'http_status':status})
        raise
    finally:client.close()
    return summarize(output,manifest)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--stage',choices=['prepare','run'],default='run')
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/frozen_sequential_15_v1')
    parser.add_argument('--max-turns',type=int,default=20)
    args=parser.parse_args()
    manifest=prepare(args.output,args.max_turns)
    if args.stage=='prepare': print(summarize(args.output,manifest))
    else: print(run(args.output,manifest))
