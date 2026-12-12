"""Inject deterministic operator faults to measure decomposition localization cost."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from fibo_hybridqa.oak_runtime_v6 import run_function


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def inject(step):
    value=deepcopy(step);args=value.get('arguments',{});op=value['operator']
    if op=='lookup_entities':args['entity_types']=['__FAULT_CLASS__']
    elif op=='traverse_relations':args['relation_types']=['__faultRelation__']
    elif op=='project_properties':args['property_names']=['__faultProperty__']
    elif op=='column_values':args['field']='__faultField__'
    elif op=='filter_categorical':
        args['conditions']=[{**args['conditions'][0],'field':'__faultField__','values':['__faultValue__']}]
    elif op=='filter_numeric':
        args['conditions']=[{**args['conditions'][0],'field':'__faultField__'}]
    elif op=='filter_relation_connected':
        args['conditions']=[{**args['conditions'][0],'relation_types':['__faultRelation__']}]
    else:return None
    return value


def empty_value(value):
    if value is None:return True
    if isinstance(value,list):return not value
    if isinstance(value,dict):
        if 'entities' in value or 'relations' in value:
            return not (value.get('entities') or value.get('relations'))
        return not value
    if isinstance(value,str):return not value.strip()
    return False


def locate(function,arguments,schema,graph):
    try:
        result=run_function(function,arguments,schema,graph)
        trace=result.get('trace',[])
        error=None
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
        trace=getattr(exc,'partial_trace',[])
        error=getattr(exc,'code',type(exc).__name__)
    for index,step in enumerate(trace):
        if empty_value(step.get('value')):
            return {'localized':True,'steps_to_detection':index+1,
                'step_id':step.get('step_id'),'error':error,
                'trace_length':len(trace),'reason':'first_empty_value'}
    if error:
        return {'localized':True,'steps_to_detection':len(trace)+1,
            'step_id':trace[-1].get('step_id') if trace else None,
            'error':error,'trace_length':len(trace),'reason':'exception'}
    return {'localized':False,'steps_to_detection':None,'step_id':None,
        'error':None,'trace_length':len(trace),'reason':'fault_not_observed'}


def run(graph_root,source_train,auto_results,output):
    graph_root=Path(graph_root);source_train=Path(source_train)
    rows=[row for row in read(auto_results)['results'] if row.get('status')=='completed']
    records=[]
    for row in rows:
        sequence=row['sequence'];selected=row['selected'];folder=source_train/f'questions/{sequence:03d}'
        schema=read(folder/'schema_adopted.json')
        library=read(folder/'functions_adopted.json')
        graph=read(graph_root/f'{sequence:03d}/graph.json')
        target=next(fn for fn in library if fn['id']==selected['function_id'])
        helper=selected['helper'];downstream=selected['downstream'];probe=selected['probe']
        helper_names={p['name'] for p in helper['parameters']}
        helper_args={key:value for key,value in probe.items() if key in helper_names}
        helper_clean=run_function(helper,helper_args,schema,graph)
        downstream_names={p['name'] for p in downstream['parameters']}-{'input_records'}
        downstream_args={'input_records':helper_clean['value'],
            **{key:value for key,value in probe.items() if key in downstream_names}}
        helper_ids={step['id'] for step in helper['steps']}
        for index,step in enumerate(target['steps']):
            faulty=inject(step)
            if faulty is None:continue
            baseline_fn={**deepcopy(target),'steps':deepcopy(target['steps'])}
            baseline_fn['steps'][index]=faulty
            baseline=locate(baseline_fn,probe,schema,graph)
            if not baseline['localized']:continue
            if step['id'] in helper_ids:
                part='helper';part_fn={**deepcopy(helper),'steps':deepcopy(helper['steps'])}
                part_index=next(i for i,item in enumerate(part_fn['steps']) if item['id']==step['id'])
                part_fn['steps'][part_index]=faulty
                decomposed=locate(part_fn,helper_args,schema,graph)
                part_steps=len(part_fn['steps'])
            else:
                part='downstream';part_fn={**deepcopy(downstream),'steps':deepcopy(downstream['steps'])}
                matches=[i for i,item in enumerate(part_fn['steps']) if item['id']==step['id']]
                if not matches:continue
                part_fn['steps'][matches[0]]=faulty
                decomposed=locate(part_fn,downstream_args,schema,graph)
                part_steps=len(part_fn['steps'])
            records.append({'sequence':sequence,'step_id':step['id'],'operator':step['operator'],
                'part':part,'baseline':baseline,'decomposed':decomposed,
                'baseline_function_steps':len(target['steps']),'decomposed_function_steps':part_steps,
                'baseline_search_space':len(target['steps']),'decomposed_search_space':part_steps})
    effective=[row for row in records if row['decomposed']['localized']]
    reduction=[1-row['decomposed_search_space']/row['baseline_search_space'] for row in effective]
    localization_reduction=[1-row['decomposed']['steps_to_detection']/
        row['baseline']['steps_to_detection'] for row in effective]
    metrics={'questions':len(rows),'injections_observed':len(records),
        'effective_comparisons':len(effective),
        'avg_search_space_reduction':sum(reduction)/len(reduction) if reduction else None,
        'avg_localization_step_reduction':sum(localization_reduction)/len(localization_reduction)
            if localization_reduction else None,
        'baseline_avg_search_space':sum(row['baseline_search_space'] for row in effective)/len(effective)
            if effective else None,
        'decomposed_avg_search_space':sum(row['decomposed_search_space'] for row in effective)/len(effective)
            if effective else None}
    output.mkdir(parents=True,exist_ok=False)
    write(output/'faults.json',{'version':'decomposition-fault-injection-v1',
        'auto_results':str(auto_results),'graph_root':str(graph_root),
        'source_train':str(source_train),'uses_model_calls':False,'uses_gold':False,
        'metrics':metrics,'records':records})
    lines=['# 分解故障注入：排错定位成本','',
        f"- 题数：{metrics['questions']}",
        f"- 有效故障比较：{metrics['effective_comparisons']}/{metrics['injections_observed']}",
        f"- 平均函数搜索空间：{metrics['baseline_avg_search_space']:.2f} → "
        f"{metrics['decomposed_avg_search_space']:.2f}",
        f"- 平均搜索空间下降：{metrics['avg_search_space_reduction']:.2%}",
        f"- 平均首次定位步骤下降：{metrics['avg_localization_step_reduction']:.2%}",'',
        '| 题 | step | operator | part | 搜索空间 A/B | 首次定位步骤 A/B |',
        '|---:|---|---|---|---:|---:|']
    for row in effective:
        lines.append(f"| {row['sequence']} | {row['step_id']} | {row['operator']} | {row['part']} | "
            f"{row['baseline_search_space']}/{row['decomposed_search_space']} | "
            f"{row['baseline']['steps_to_detection']}/{row['decomposed']['steps_to_detection']} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--auto-results',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    run(args.graph_root,args.source_train,args.auto_results,args.output)


if __name__=='__main__':main()
