"""Repair-side decomposition pilot with pure-pipeline and decomposed Agent arms."""
import argparse
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import answer_contract,load_inputs,model_roles,role_environment,score
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v6 import check_proposal,exercise,select_catalog
from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.grounding_patterns_v6 import compose_grounding_context,summarize_grounding
from fibo_hybridqa.matching_policy_v6 import catalog
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from fibo_hybridqa.requirements_v2 import validate_portability


def run(output,question_index,target_function_id,helper_id,helper_pilot,graph_root,source_train):
    output.mkdir(parents=True,exist_ok=False)
    sources,questions,gold,metric=load_inputs('train');q=questions[question_index-1];source=sources[q['context_id']]
    material=s.source_material(source);graph=json.loads((graph_root/f'{question_index:03d}/graph.json').read_text(encoding='utf-8'))
    schema=json.loads((source_train/f'questions/{question_index:03d}/schema_adopted.json').read_text(encoding='utf-8'))
    requirements=json.loads((source_train/f'questions/{question_index:03d}/requirements.json').read_text(encoding='utf-8'))['requirements']
    coverage=json.loads((source_train/f'questions/{question_index:03d}/requirement_coverage.json').read_text(encoding='utf-8'))
    existing=json.loads((source_train/f'questions/{question_index:03d}/functions_adopted.json').read_text(encoding='utf-8'))
    target=next(fn for fn in existing if fn['id']==target_function_id)
    helper_set=json.loads((helper_pilot/f'{question_index:03d}/functions.json').read_text(encoding='utf-8'))
    helper=next(fn for fn in helper_set if fn['id']==helper_id)
    helper_tests=json.loads((helper_pilot/f'{question_index:03d}/function_tests.json').read_text(encoding='utf-8'))
    record_fixture=next(t['result']['value'] for t in helper_tests
        if t['function_id']==helper_id and t.get('status')=='passed'
        and t.get('result',{}).get('kind')=='records' and t['result']['value'])
    previous=[target,helper]
    prompt=(ROOT/'prompts/function_pipeline_hybridqa_v6/decompose.md').read_text(encoding='utf-8')
    save(output/'manifest.json',{'version':'repair-decomposition-pilot-v1',
        'created_at':datetime.now().astimezone().isoformat(),'question_id':q['id'],
        'target_function_id':target_function_id,'helper_id':helper_id,
        'graph_root':str(graph_root),'helper_pilot':str(helper_pilot),
        'model_roles':model_roles(),'gold_sent_to_build_or_agent':False,
        'baseline_arm':'pure pipeline only','decomposed_arm':'records helper + accepted downstream tools'})
    client=ModelClient(role_environment('main'))
    try:
        def validate(value):
            if value.get('remove_ids'):raise ValueError('Decomposition pilot cannot remove the pure-pipeline baseline')
            checked=check_proposal(previous,value,schema,material)
            validate_portability(checked,graph)
            return checked
        proposal,key=s.invoke(client,prompt,{'question':q['question'],'target_function':target,
            'previous_functions':previous,'record_fixtures':record_fixture,'schema':schema,
            'graph':graph,'requirements':requirements,'answer_contract':answer_contract(),
            'operator_contracts':catalog(),'grounding_context':compose_grounding_context(schema,coverage)},
            s.FunctionPatch,validate,output/'cache')
        library,tests=s.patch_functions(previous,proposal,schema,material)
        records=exercise(client,q['question'],schema,graph,library,tests,output/'cache')
        available,report=select_catalog(previous,proposal,library,records,schema,material)
        semantic=audit(available,records);grounding=summarize_grounding(semantic)
        save(output/'proposal.json',proposal);save(output/'function_tests.json',records)
        save(output/'catalog_validation.json',report);save(output/'functions.json',available)
        save(output/'function_semantic_audit.json',semantic)
        save(output/'function_grounding_summary.json',grounding)
        accepted=[fid for fid in report['accepted_upsert_ids']]
        decomposed={fn['id']:fn for fn in available}
        downstream=[decomposed[fid] for fid in accepted if fid!=helper_id]
        agent_prompt=(ROOT/'prompts/function_pipeline_hybridqa_v6/agent.md').read_text(encoding='utf-8')
        baseline_trace=run_agent(client,agent_prompt,q['question'],schema,graph,output/'cache',functions=[target])
        decomposed_trace=run_agent(client,agent_prompt,q['question'],schema,graph,output/'cache',
            functions=[helper,*downstream])
        baseline_metrics=score(baseline_trace,gold[q['id']],metric)
        decomposed_metrics=score(decomposed_trace,gold[q['id']],metric)
        save(output/'baseline_agent_trace.json',baseline_trace);save(output/'decomposed_agent_trace.json',decomposed_trace)
        result={'status':'completed','request_key':key,'accepted_upsert_ids':accepted,
            'pending_upsert_ids':report['pending_upsert_ids'],
            'pattern_counts':grounding['pattern_counts'],
            'specialization_or_adaptation_count':sum(grounding['pattern_counts'].get(x,0)
                for x in ('specialization','adaptation')),
            'baseline_agent':{'answer':baseline_trace.get('answer'),'metrics':baseline_metrics,
                'answer_functions':baseline_trace.get('answer_functions',[])},
            'decomposed_agent':{'answer':decomposed_trace.get('answer'),'metrics':decomposed_metrics,
                'answer_functions':decomposed_trace.get('answer_functions',[])},
            'answer_equal':baseline_trace.get('answer')==decomposed_trace.get('answer')}
        save(output/'result.json',result)
        print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    finally:client.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--question-index',type=int,required=True)
    parser.add_argument('--target-function-id',required=True)
    parser.add_argument('--helper-id',required=True)
    parser.add_argument('--helper-pilot',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    args=parser.parse_args();run(args.output,args.question_index,args.target_function_id,
        args.helper_id,args.helper_pilot,args.graph_root,args.source_train)


if __name__=='__main__':
    main()
