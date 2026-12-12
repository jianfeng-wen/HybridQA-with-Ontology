"""Build one shared domain graph and measure records-helper reuse across questions."""
import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.auto_decomposition_catalog_v6 import candidate_for_record
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.shared_domain_graph_v6 import build_shared_graph,digest


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def tests_for(folder,function_id):
    result=[]
    for path in sorted(folder.glob('**/function_tests.json')):
        value=read(path);items=value.get('tests',[]) if isinstance(value,dict) else value
        result.extend(item for item in items
            if item.get('function_id')==function_id and item.get('status')=='passed'
            and isinstance(item.get('arguments'),dict))
    return result


def function_signature(function):
    params=function.get('parameters',[])
    param_names={p['name']:f'p{index}' for index,p in enumerate(params)}
    step_names={step['id']:f's{index}' for index,step in enumerate(function.get('steps',[]))}
    def normalize(value):
        if isinstance(value,dict):
            result={}
            for key,item in value.items():
                if key=='$param':result[key]=param_names.get(item,item)
                elif key=='$step':result[key]=step_names.get(item,item)
                else:result[key]=normalize(item)
            return result
        if isinstance(value,list):return [normalize(item) for item in value]
        return value
    parameters=[{key:p.get(key) for key in
        ('kind','class_id','property_id','required','nullable','slot','resolver')}
        for p in params]
    steps=[{'operator':step['operator'],'arguments':normalize(step.get('arguments',{})),
        'expression':step.get('expression')} for step in function.get('steps',[])]
    return digest({'parameters':parameters,'steps':steps,
        'output_kind':function.get('output_kind'),'answer_ready':function.get('answer_ready'),
        'semantic_task':function.get('semantic_task')})


def probe_signature(function,arguments):
    order={p['name']:index for index,p in enumerate(function.get('parameters',[]))}
    return digest({f'p{order[key]}':value for key,value in arguments.items() if key in order})


def run(output,source_train,indices):
    output.mkdir(parents=True,exist_ok=False)
    source_train=Path(source_train)
    schema=read(source_train/'schema_final.json')
    sources,questions,gold,metric=load_inputs('train')
    context_graphs={}
    for sequence in indices:
        question=questions[sequence-1]
        graph=read(source_train/f'questions/{sequence:03d}/graph_adopted.json')
        context_graphs[question['context_id']]=graph
    shared,graph_report=build_shared_graph(schema,context_graphs)
    shared=enrich(schema,shared)
    save(output/'schema.json',schema);save(output/'shared_graph.json',shared)
    save(output/'graph_report.json',graph_report)
    all_functions={};all_ids=set();applications=[]
    for sequence in indices:
        folder=source_train/f'questions/{sequence:03d}'
        for function in read(folder/'functions_adopted.json'):
            all_functions[(function['id'],s.digest(function))]=function
            all_ids.add(function['id'])
    execution_rows=[];execution_cache={};candidate_cache={}
    for sequence in indices:
        folder=source_train/f'questions/{sequence:03d}'
        library=read(folder/'functions_adopted.json')
        independent=enrich(schema,read(folder/'graph_adopted.json'))
        question=questions[sequence-1]
        for function in library:
            for test in tests_for(folder,function['id']):
                args=test['arguments'];cache_key=(s.digest(function),digest(args))
                if cache_key not in execution_cache:
                    try:
                        left=run_function(function,args,schema,independent,prepared=True)
                        left_ok=left['value'] not in (None,[],'',0)
                        left_value=left['value']
                    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError):
                        left_ok=False;left_value=None
                    try:
                        right=run_function(function,args,schema,shared,prepared=True)
                        right_ok=right['value'] not in (None,[],'',0)
                        right_value=right['value']
                    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError):
                        right_ok=False;right_value=None
                    execution_cache[cache_key]=(left_ok,left_value,right_ok,right_value)
                left_ok,left_value,right_ok,right_value=execution_cache[cache_key]
                execution_rows.append({'sequence':sequence,'question_id':question['id'],
                    'function_id':function['id'],'independent_ok':left_ok,
                    'shared_ok':right_ok,'value_equal':left_value==right_value})
                if not right_ok:continue
                if cache_key not in candidate_cache:
                    candidate_cache[cache_key]=candidate_for_record(
                        function,test,schema,shared,all_ids,prepared=True)
                candidate=candidate_cache[cache_key]
                if candidate:
                    applications.append({'sequence':sequence,'question_id':question['id'],
                        'function_id':function['id'],
                        'downstream_id':candidate['downstream']['id'],
                        'helper_signature':function_signature(candidate['helper']),
                        'downstream_signature':function_signature(candidate['downstream']),
                        'helper_steps':len(candidate['helper']['steps']),
                        'probe_signature':probe_signature(
                            candidate['helper'],candidate['arguments']),
                        'boundary':candidate['boundary'],
                        'step_reduction':candidate['step_reduction']})
    groups=defaultdict(list)
    for row in applications:groups[row['helper_signature']].append(row)
    helper_groups=[]
    for signature,rows in groups.items():
        helper_groups.append({'helper_signature':signature,
            'questions':sorted({row['question_id'] for row in rows}),
            'downstream_functions':sorted({row['downstream_signature'] for row in rows}),
            'applications':len(rows),'helper_steps':max(row['helper_steps'] for row in rows),
            'probe_signatures':sorted({row['probe_signature'] for row in rows})})
    helper_groups.sort(key=lambda row:(len(row['questions']),
        len(row['downstream_functions']),row['applications']),reverse=True)
    shared_groups=[row for row in helper_groups
        if len(row['questions'])>1 and len(row['downstream_functions'])>1]
    duplicate_bodies=sum(len(row['questions'])-1 for row in shared_groups)
    duplicate_steps=sum((len(row['questions'])-1)*row['helper_steps'] for row in shared_groups)
    repeated_probe_count=sum(len(row['probe_signatures'])<row['applications']
        for row in helper_groups)
    unique_executions=sum(len(row['probe_signatures']) for row in helper_groups)
    execution_rows_count=sum(row['shared_ok'] for row in execution_rows)
    metrics={'questions':len(indices),'shared_entities':graph_report['shared_entity_count'],
        'merged_entity_occurrences':graph_report['merged_entity_occurrences'],
        'graph_skipped_items':graph_report['skipped_count'],
        'function_test_cases':len(execution_rows),
        'independent_passed':sum(row['independent_ok'] for row in execution_rows),
        'shared_passed':execution_rows_count,
        'shared_value_equal':sum(row['value_equal'] for row in execution_rows),
        'candidate_applications':len(applications),
        'unique_helper_signatures':len(helper_groups),
        'shared_helper_groups':len(shared_groups),
        'max_questions_per_helper':max((len(row['questions']) for row in helper_groups),default=0),
        'max_downstreams_per_helper':max((len(row['downstream_functions'])
            for row in helper_groups),default=0),
        'duplicate_helper_bodies_avoided':duplicate_bodies,
        'duplicate_helper_steps_avoided':duplicate_steps,
        'identical_probe_repeat_groups':repeated_probe_count,
        'potential_duplicate_helper_executions_avoided':sum(
            max(0,row['applications']-len(row['probe_signatures'])) for row in helper_groups)}
    result={'version':'shared-domain-reuse-v1','indices':indices,
        'scope':'23 later football questions; shared final Schema; no new Build calls',
        'uses_model_calls':False,'uses_gold_for_agent':False,
        'metrics':metrics,'helper_groups':helper_groups,
        'execution_rows':execution_rows,'applications':applications}
    save(output/'results.json',result)
    lines=['# 同领域共享图谱跨题复用','',
        f"- 题目：{metrics['questions']}",
        f"- 共享实体：{metrics['shared_entities']}（合并重复出现 {metrics['merged_entity_occurrences']} 次）",
        f"- 图投影跳过项：{metrics['graph_skipped_items']}",
        f"- 函数测试：independent {metrics['independent_passed']}/{metrics['function_test_cases']}，"
        f"shared {metrics['shared_passed']}/{metrics['function_test_cases']}，"
        f"值一致 {metrics['shared_value_equal']}/{metrics['function_test_cases']}",
        f"- 有效 helper 应用：{metrics['candidate_applications']}",
        f"- 唯一 helper 结构：{metrics['unique_helper_signatures']}",
        f"- 跨题且跨下游的 helper：{metrics['shared_helper_groups']}",
        f"- 单 helper 最多覆盖题数：{metrics['max_questions_per_helper']}",
        f"- 单 helper 最多下游函数：{metrics['max_downstreams_per_helper']}",
        f"- 避免重复 helper 定义：{metrics['duplicate_helper_bodies_avoided']}",
        f"- 避免重复 helper 步骤：{metrics['duplicate_helper_steps_avoided']}",
        f"- 重复相同 probe 组：{metrics['identical_probe_repeat_groups']}",
        f"- 潜在重复 helper 执行节省：{metrics['potential_duplicate_helper_executions_avoided']}",'',
        '| helper | 题数 | 下游数 | 应用数 | helper步数 |','|---|---:|---:|---:|---:|']
    for row in helper_groups[:20]:
        lines.append(f"| {row['helper_signature'][:12]} | {len(row['questions'])} | "
            f"{len(row['downstream_functions'])} | {row['applications']} | {row['helper_steps']} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,
        default=ROOT/'outputs/schema_generalization_full35_test15_seed20261210_v1/train')
    parser.add_argument('--indices',type=int,nargs='+',
        default=[12,*range(14,36)])
    args=parser.parse_args();run(args.output,args.source_train,args.indices)


if __name__=='__main__':main()
