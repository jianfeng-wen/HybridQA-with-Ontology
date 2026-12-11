"""Search validated pipeline boundaries and compute decomposition engineering metrics."""
import argparse
import json
from pathlib import Path
import platform
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v6 import check_proposal,exercise,select_catalog
from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.grounding_patterns_v6 import classify_grounding,summarize_grounding
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.pipeline_decomposition_v6 import split_pipeline


def tests_for(folder,function_id):
    rows=[]
    for path in sorted(folder.glob('**/function_tests.json')):
        value=json.loads(path.read_text(encoding='utf-8'))
        items=value.get('tests',[]) if isinstance(value,dict) else value
        for test in items:
            if test.get('function_id')==function_id and test.get('status')=='passed':
                rows.append(test)
    return rows


def implementation_hashes():
    paths=[ROOT/'scripts/run_auto_decomposition_search_v1.py',
        ROOT/'src/fibo_hybridqa/pipeline_decomposition_v6.py',
        ROOT/'src/fibo_hybridqa/function_catalog_policy_v6.py',
        ROOT/'src/fibo_hybridqa/function_semantic_audit_v6.py',
        ROOT/'src/fibo_hybridqa/grounding_patterns_v6.py',
        ROOT/'src/fibo_hybridqa/oak_runtime_v6.py']
    def digest(path):
        import hashlib
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return {path.relative_to(ROOT).as_posix():digest(path) for path in paths}


def equivalent(left,right):
    def value(x):
        return x[0] if isinstance(x,list) and len(x)==1 else x
    return value(left)==value(right)


def _add_rejection(diagnostics,code,function_id=None,boundary=None,test_index=None,detail=None):
    diagnostics['rejection_counts'][code]=diagnostics['rejection_counts'].get(code,0)+1
    if len(diagnostics['rejections'])<30:
        diagnostics['rejections'].append({'code':code,'function_id':function_id,
            'boundary':boundary,'test_index':test_index,'detail':detail})


def _error_detail(error):
    return (type(error).__name__+': '+str(error))[:300]


def no_split_reason(diagnostics):
    if diagnostics['pipeline_function_count']==0:
        return 'no_pipeline_functions'
    if diagnostics['pipeline_functions_with_passed_tests']==0:
        return 'no_passed_pipeline_tests'
    if diagnostics['runnable_baseline_test_count']==0:
        return 'no_runnable_baseline'
    if diagnostics['boundary_attempt_count']==0:
        return 'no_entity_records_boundary'
    counts={code:count for code,count in diagnostics['rejection_counts'].items()
        if code!='no_passed_tests'}
    return max(counts,key=counts.get) if counts else 'no_valid_candidate'


def run(output,graph_root,source_train,indices):
    output.mkdir(parents=True,exist_ok=False)
    manifest={'version':'auto-decomposition-search-v1','scope':
        'saved-graph offline function decomposition and execution-only admission',
        'graph_root':str(graph_root),'source_train':str(source_train),'indices':indices,
        'uses_model_calls':False,'uses_gold':False,'uses_em_f1':False,
        'python_version':platform.python_version(),'implementation_sha256':implementation_hashes()}
    save(output/'manifest.json',manifest)
    sources,questions,_,_=load_inputs('train');material={};rows=[]
    for n in indices:
        q=questions[n-1];source=sources[q['context_id']];material.update(s.source_material(source))
        folder=source_train/'questions'/f'{n:03d}'
        schema=json.loads((folder/'schema_adopted.json').read_text(encoding='utf-8'))
        graph=json.loads((graph_root/f'{n:03d}/graph.json').read_text(encoding='utf-8'))
        library=json.loads((folder/'functions_adopted.json').read_text(encoding='utf-8'))
        candidates=[];diagnostics={'function_count':len(library),'pipeline_function_count':0,
            'pipeline_functions_with_passed_tests':0,'runnable_baseline_test_count':0,
            'boundary_attempt_count':0,'rejection_counts':{},'rejections':[]}
        for fn in library:
            if len(fn['steps'])<4:continue
            diagnostics['pipeline_function_count']+=1
            function_tests=tests_for(folder,fn['id'])
            if function_tests:
                diagnostics['pipeline_functions_with_passed_tests']+=1
            else:
                _add_rejection(diagnostics,'no_passed_tests',fn['id'])
            for test_index,test in enumerate(function_tests):
                args=test.get('arguments')
                if not isinstance(args,dict):
                    _add_rejection(diagnostics,'test_arguments_not_object',fn['id'],test_index=test_index)
                    continue
                try:baseline=run_function(fn,args,schema,graph)
                except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
                    _add_rejection(diagnostics,'baseline_execution_error',fn['id'],
                        test_index=test_index,detail=_error_detail(error))
                    continue
                if baseline['value'] in (None,[],'',0):
                    _add_rejection(diagnostics,'baseline_empty',fn['id'],test_index=test_index)
                    continue
                diagnostics['runnable_baseline_test_count']+=1
                for index,step in enumerate(fn['steps'][:-1]):
                    helper_id=fn['id']+'_records_'+str(index)
                    downstream_id=fn['id']+'_down_'+str(index)
                    try:helper,downstream=split_pipeline(fn,step['id'],helper_id,downstream_id,schema)
                    except ValueError as error:
                        _add_rejection(diagnostics,'split_rejected',fn['id'],step['id'],
                            test_index, _error_detail(error))
                        continue
                    diagnostics['boundary_attempt_count']+=1
                    helper_names={p['name'] for p in helper['parameters']}
                    helper_args={k:v for k,v in args.items() if k in helper_names}
                    down_names={p['name'] for p in downstream['parameters']}-{'input_records'}
                    try:
                        records=run_function(helper,helper_args,schema,graph)
                        if not records['value']:
                            _add_rejection(diagnostics,'helper_empty',fn['id'],step['id'],test_index)
                            continue
                    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
                        _add_rejection(diagnostics,'helper_execution_error',fn['id'],step['id'],
                            test_index,_error_detail(error))
                        continue
                    try:
                        down_args={'input_records':records['value'],
                            **{k:v for k,v in args.items() if k in down_names}}
                        result=run_function(downstream,down_args,schema,graph)
                    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
                        _add_rejection(diagnostics,'downstream_execution_error',fn['id'],step['id'],test_index,
                            _error_detail(error))
                        continue
                    if not equivalent(baseline['value'],result['value']):
                        _add_rejection(diagnostics,'value_mismatch',fn['id'],step['id'],
                            test_index,json.dumps({'baseline':baseline['value'],
                                'decomposed':result['value']},ensure_ascii=False)[:300])
                        continue
                    proposal={'upsert':[helper,downstream],'remove_ids':[],'rationale':'auto decomposition',
                        'tests':[{'function_id':helper['id'],'arguments':helper_args,
                            'purpose':'records boundary','answers_question':False,'expectation':'nonempty'},
                            {'function_id':downstream['id'],'arguments':down_args,
                            'purpose':'downstream equivalence','answers_question':True,'expectation':'nonempty'}]}
                    try:
                        checked=check_proposal([],proposal,schema,material)
                        records_test=exercise(None,q['question'],schema,graph,[helper,downstream],checked['tests'],output/'cache')
                        available,report=select_catalog([],checked,[helper,downstream],records_test,schema,material)
                    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
                        _add_rejection(diagnostics,'catalog_admission_error',fn['id'],step['id'],
                            test_index,_error_detail(error))
                        continue
                    audit_rows=audit(available,records_test);grounding=summarize_grounding(audit_rows)
                    simple=sum(grounding['pattern_counts'].get(x,0) for x in ('specialization','adaptation'))
                    original_steps=len(fn['steps']);max_steps=max(len(helper['steps']),len(downstream['steps']))
                    original_sub=len(classify_grounding(fn)['substantive_operators'])
                    max_sub=max(len(classify_grounding(helper)['substantive_operators']),
                                len(classify_grounding(downstream)['substantive_operators']))
                    candidates.append({'function_id':fn['id'],'boundary':step['id'],
                        'helper':helper,'downstream':downstream,'probe':args,
                        'baseline_value':baseline['value'],'decomposed_value':result['value'],
                        'pattern_counts':grounding['pattern_counts'],'simple_pattern_count':simple,
                        'original_steps':original_steps,'max_decomposed_steps':max_steps,
                        'step_reduction':1-max_steps/original_steps,
                        'original_substantive':original_sub,'max_decomposed_substantive':max_sub,
                        'substantive_reduction':1-max_sub/original_sub if original_sub else 0,
                        'accepted_upsert_ids':report['accepted_upsert_ids']})
        if candidates:
            chosen=max(candidates,key=lambda row:(row['simple_pattern_count'],row['step_reduction'],
                row['substantive_reduction']))
            row={'sequence':n,'status':'completed','selected':chosen,'candidate_count':len(candidates),
                'graph_sha256':s.digest(graph),'schema_sha256':s.digest(schema),
                'library_sha256':s.digest(library),'diagnostics':diagnostics}
        else:
            row={'sequence':n,'status':'no_valid_split','candidate_count':0,
                'reason':no_split_reason(diagnostics),'graph_sha256':s.digest(graph),
                'schema_sha256':s.digest(schema),'library_sha256':s.digest(library),
                'diagnostics':diagnostics}
        rows.append(row);print(str(n)+' '+row['status'],flush=True)
    completed=[r for r in rows if r['status']=='completed'];selected=[r['selected'] for r in completed]
    no_split_counts={}
    for row in rows:
        if row['status']=='no_valid_split':
            no_split_counts[row['reason']]=no_split_counts.get(row['reason'],0)+1
    metrics={'selected':len(rows),'decomposed':len(completed),'decomposition_rate':len(completed)/len(rows),
        'avg_step_reduction':sum(x['step_reduction'] for x in selected)/len(selected) if selected else None,
        'avg_substantive_reduction':sum(x['substantive_reduction'] for x in selected)/len(selected) if selected else None,
        'simple_pattern_questions':sum(x['simple_pattern_count']>0 for x in selected),
        'total_generated_functions':len(selected)*2,'no_split_reason_counts':no_split_counts}
    save(output/'results.json',{'metrics':metrics,'results':rows})
    lines=['# 自动 Repair-side 分解搜索','',f"- 输入题：{metrics['selected']}",
        f"- 找到有效拆分：{metrics['decomposed']}/{metrics['selected']}",
        f"- 平均步数下降：{metrics['avg_step_reduction']:.2%}" if metrics['avg_step_reduction'] is not None else '- 平均步数下降：n/a',
        f"- 平均 substantive 下降：{metrics['avg_substantive_reduction']:.2%}" if metrics['avg_substantive_reduction'] is not None else '- 平均 substantive 下降：n/a',
        f"- 简单模式题：{metrics['simple_pattern_questions']}/{metrics['decomposed']}",'',
        '| 题 | 状态 | 函数 | 边界 | 步数下降 | substantive下降 | patterns |','|---:|---|---|---|---:|---:|---|']
    for row in rows:
        if row['status']=='completed':
            x=row['selected'];lines.append(f"| {row['sequence']} | completed | {x['function_id']} | {x['boundary']} | "
                f"{x['step_reduction']:.2%} | {x['substantive_reduction']:.2%} | {json.dumps(x['pattern_counts'],ensure_ascii=False)} |")
        else:lines.append(f"| {row['sequence']} | no_valid_split | {row['reason']} | - | - | - | - |")
    lines+=['','## 未拆分诊断','',
        '这些类别只描述离线拆分搜索为何没有生成候选，不等价于函数本身不可执行。','',
        '| 题 | 主原因 | pipeline函数 | 有通过测试 | baseline可执行 | 已尝试边界 | 拒绝计数 |',
        '|---:|---|---:|---:|---:|---:|---|']
    for row in rows:
        if row['status']!='no_valid_split':continue
        d=row['diagnostics'];lines.append(
            f"| {row['sequence']} | {row['reason']} | {d['pipeline_function_count']} | "
            f"{d['pipeline_functions_with_passed_tests']} | {d['runnable_baseline_test_count']} | "
            f"{d['boundary_attempt_count']} | {json.dumps(d['rejection_counts'],ensure_ascii=False)} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--indices',type=int,nargs='+',required=True)
    args=parser.parse_args();run(args.output,args.graph_root,args.source_train,args.indices)


if __name__=='__main__':main()
