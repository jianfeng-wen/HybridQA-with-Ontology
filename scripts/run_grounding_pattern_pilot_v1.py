"""Compose-only pilot for specialization/adaptation grounding patterns."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import answer_contract,load_inputs,model_roles,role_environment
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v6 import check_proposal,exercise,select_catalog
from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.grounding_patterns_v6 import compose_grounding_context,summarize_grounding
from fibo_hybridqa.matching_policy_v6 import catalog
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.requirements_v2 import validate_portability


DEFAULT_GRAPH_ROOT=ROOT/'outputs/build_generalization_12_hardened_20261212_v1'
DEFAULT_SOURCE_TRAIN=ROOT/'outputs/schema_generalization_full35_test15_seed20261210_v1/train'
PROMPT=ROOT/'prompts/function_pipeline_hybridqa_v6/compose.md'


def add_query_bound_tests(function,tests):
    for fn in function['upsert']:
        required=[p for p in fn['parameters'] if p.get('required',True)]
        if (fn.get('answer_ready',True) and all(p.get('slot') for p in required)
                and not any(t['function_id']==fn['id'] and t.get('arguments') is None for t in tests)):
            tests.append({'function_id':fn['id'],'arguments':None,
                'purpose':'Required query binding and execution test',
                'answers_question':True,'expectation':'nonempty'})
    return tests


def run(output,graph_root,source_train,indices):
    output.mkdir(parents=True,exist_ok=False)
    sources,questions,_,_=load_inputs('train');prompt=PROMPT.read_text(encoding='utf-8')
    manifest={'version':'grounding-pattern-pilot-v1','created_at':datetime.now().astimezone().isoformat(),
        'indices':indices,'graph_root':str(graph_root),'scope':'Compose + function execution tests only',
        'previous_functions':[],'agent':'not executed','judge':'not executed','gold_sent':False,
        'compose_prompt_sha256':s.digest(prompt),'model_roles':model_roles()}
    save(output/'manifest.json',manifest)
    client=ModelClient(role_environment('main'));rows=[]
    try:
        for n in indices:
            question=questions[n-1];source=sources[question['context_id']];material=s.source_material(source)
            folder=output/f'{n:03d}';folder.mkdir()
            graph=json.loads((graph_root/f'{n:03d}/graph.json').read_text(encoding='utf-8'))
            schema=json.loads((source_train/f'questions/{n:03d}/schema_adopted.json').read_text(encoding='utf-8'))
            requirements=json.loads((source_train/f'questions/{n:03d}/requirements.json').read_text(encoding='utf-8'))['requirements']
            coverage=json.loads((source_train/f'questions/{n:03d}/requirement_coverage.json').read_text(encoding='utf-8'))
            print('COMPOSE '+str(n),flush=True)
            try:
                def validate(value):
                    return validate_portability(check_proposal([],value,schema,material),graph)
                proposal,key=s.invoke(client,prompt,{'question':question['question'],'schema':schema,
                    'graph':graph,'previous_functions':[],'previous_feedback':None,
                    'requirements':requirements,'answer_contract':answer_contract(),
                    'operator_contracts':catalog(),'grounding_context':compose_grounding_context(schema,coverage)},
                    s.FunctionPatch,validate,folder/'cache')
                library,tests=s.patch_functions([],proposal,schema,material)
                tests=add_query_bound_tests(proposal,tests)
                records=exercise(client,question['question'],schema,graph,library,tests,folder/'cache')
                available,report=select_catalog([],proposal,library,records,schema,material)
                semantic=audit(available,records);grounding=summarize_grounding(semantic)
                save(folder/'proposal.json',proposal);save(folder/'functions.json',library)
                save(folder/'function_tests.json',records);save(folder/'catalog_validation.json',report)
                save(folder/'function_semantic_audit.json',semantic)
                save(folder/'function_grounding_summary.json',grounding)
                row={'sequence':n,'question_id':question['id'],'status':'completed','request_key':key,
                    'proposed_functions':len(proposal['upsert']),'available_functions':len(available),
                    'accepted_upsert_ids':report['accepted_upsert_ids'],
                    'pending_upsert_ids':report['pending_upsert_ids'],
                    'pattern_counts':grounding['pattern_counts'],
                    'suggestion_counts':grounding['suggestion_counts'],
                    'specialization_or_adaptation_count':sum(
                        grounding['pattern_counts'].get(mode,0) for mode in ('specialization','adaptation'))}
                save(folder/'summary.json',row);rows.append(row)
                print('DONE '+str(n)+' patterns='+json.dumps(row['pattern_counts']),flush=True)
            except Exception as exc:
                row={'sequence':n,'question_id':question['id'],'status':'failed',
                    'error_type':type(exc).__name__,'error':str(exc)[:2400]}
                save(folder/'summary.json',row);rows.append(row)
                print('FAILED '+str(n)+' '+type(exc).__name__,flush=True)
    finally:client.close()
    completed=[row for row in rows if row['status']=='completed']
    metrics={'selected':len(rows),'completed':len(completed),
        'functions':sum(row['available_functions'] for row in completed),
        'specialization_or_adaptation_functions':sum(row['specialization_or_adaptation_count'] for row in completed),
        'simple_pattern_question_count':sum(row['specialization_or_adaptation_count']>0 for row in completed)}
    save(output/'results.json',{'metrics':metrics,'results':rows})
    lines=['# Grounding pattern Compose pilot','',f"样本：{len(rows)}；只运行 Compose 和函数执行测试。",'',
        f"- Compose 成功：{len(completed)}/{len(rows)}",
        f"- 可用函数：{metrics['functions']}",
        f"- specialization/adaptation 函数：{metrics['specialization_or_adaptation_functions']}",
        f"- 至少产生一个简单模式的题：{metrics['simple_pattern_question_count']}/{len(completed)}",'',
        '| 序号 | 状态 | 提议 | 准入 | patterns | suggestions |','|---:|---|---:|---:|---|---|']
    for row in rows:
        lines.append(f"| {row['sequence']} | {row['status']} | {row.get('proposed_functions','-')} | "
            f"{row.get('available_functions','-')} | {json.dumps(row.get('pattern_counts',{}),ensure_ascii=False)} | "
            f"{json.dumps(row.get('suggestion_counts',{}),ensure_ascii=False)} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,default=DEFAULT_GRAPH_ROOT)
    parser.add_argument('--source-train',type=Path,default=DEFAULT_SOURCE_TRAIN)
    parser.add_argument('--indices',type=int,nargs='+',required=True)
    args=parser.parse_args();run(args.output,args.graph_root,args.source_train,args.indices)


if __name__=='__main__':
    main()
