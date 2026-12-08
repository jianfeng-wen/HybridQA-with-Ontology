"""Function-only training/refinement and frozen inference; no Analyze module."""
import argparse
from copy import deepcopy
import importlib
import json
from pathlib import Path
import sys
from dotenv import dotenv_values
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.source_units_v4 import build_graph
from fibo_hybridqa.frozen_function_agent import call_from_question
from fibo_hybridqa.operator_contracts import catalog
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.judge_v4 import (Diagnosis,Repair,validate_diagnosis,routes,acceptance_gate,runtime_blockers)
from fibo_hybridqa.judge_v4 import execution_index
from run_sequential_schema_v2 import ROOT,load_inputs,score,read,sha
from validate_schema_pilot import reason

PROMPTS=ROOT/'prompts/function_pipeline_v4'


def prompts():return {n:(PROMPTS/f'{n}.md').read_text(encoding='utf-8') for n in ('draft','build','compose','agent','judge','repair')}


def inference_protocol():
    names=['sequential_schema_v4.py','operator_contracts.py','function_models_v4.py',
           'oak_runtime_v4.py','frozen_function_agent.py','graph_bindings_v4.py',
           'source_units_v4.py','judge_v4.py','model_client_v4.py']
    paths=[ROOT/'src/fibo_hybridqa'/n for n in names]+[Path(__file__)]
    return {'code_sha256':{str(f.relative_to(ROOT)):sha(f) for f in paths},
            'prompts':{n:sha(PROMPTS/f'{n}.md') for n in ('build','units','agent')}}


def check_function_proposal(previous,proposal,schema,material):
    functions,tests=s.patch_functions(previous,proposal,schema,material)
    if not any(t['answers_question'] and t['arguments'] is None for t in tests):
        raise ValueError('At least one full-query task-answer test (answers_question=true, arguments=null) is required')
    # Fixed graph IDs are not portable functions. Schema IDs remain legitimate.
    for f in proposal['upsert']:
        for p in f['parameters']:
            if p['required'] and not p['slot']:
                raise ValueError('Required top-level function parameters need query slot specifications: '+p['name'])
        for step in f['steps']:
            if step['operator']=='lookup_entities' and step['arguments'].get('entity_ids') is not None:
                ids=step['arguments']['entity_ids']
                if isinstance(ids,list) and any(isinstance(x,str) for x in ids):
                    raise ValueError('Do not hardcode current graph IDs in functions; resolve semantic query slots')
    return proposal


def exercise(client,question,schema,graph,library,tests,gold,metric,cache):
    index={f['id']:f for f in library};records=[]
    for test in tests:
        record=deepcopy(test)
        try:
            fn=index[test['function_id']]
            if test['arguments'] is None:
                result,binding=call_from_question(client,question,fn,schema,graph,cache)
                record['parameter_extraction']=binding
            else:result=s.run_function(fn,test['arguments'],schema,graph)
            record.update(status='passed',result=result,semantic_status='not_task_answer_test')
            if test['answers_question']:
                metrics=score({'answer':{'kind':result['kind'],'value':result['value']}},gold,metric)
                record.update(semantic_metrics=metrics,semantic_status='passed' if metrics['em']==1 else 'failed')
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            record.update(status='failed',semantic_status='failed' if test['answers_question'] else 'not_task_answer_test',
                error=str(exc)[:2000],function_trace=getattr(exc,'partial_trace',[]))
        records.append(record)
    attempted={t['function_id'] for t in records if t['arguments'] is None}
    # Let the Agent encounter task semantics, but never expose unexecuted/failed programs.
    failed={t['function_id'] for t in records if t['status']=='failed'}
    available=[f for f in library if f['id'] in attempted-failed]
    return records,available


def evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,
             feedback=None,fixed_proposal=None,graph_feedback=None):
    graph,key,units=build_graph(client,ps['build'],source,schema,cache,repair_feedback=graph_feedback)
    s.save(folder/'source_units.json',units)
    s.save(folder/'graph.json',{'context_id':source['context_id'],'schema_sha256':s.digest(schema),**graph})
    s.export_graph(schema,graph,folder/'graph.ttl')
    if fixed_proposal is None:
        try:
            proposal,key=s.invoke(client,ps['compose'],{'question':q['question'],'schema':schema,'graph':graph,
                'previous_functions':previous,'previous_feedback':feedback,'answer_contract':s.answer_contract(),
                'operator_contracts':catalog()},s.FunctionPatch,
                lambda v:check_function_proposal(previous,v,schema,material),cache)
        except ValueError as exc:
            tests=[{'function_id':'synthesis_failed','arguments':None,'purpose':'Current task program did not pass contract validation',
                'answers_question':True,'status':'failed','semantic_status':'failed','error':str(exc),'function_trace':[]}]
            trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':'function_compilation_failed'}
            metrics=score(trace,gold,metric)
            s.save(folder/'function_tests.json',{'tests':tests,'available_function_ids':[]})
            s.save(folder/'functions.json',previous);s.save(folder/'agent_trace.json',trace);s.save(folder/'evaluation.json',metrics)
            return {'graph':graph,'functions':previous,'tests':tests,'trace':trace,'metrics':metrics,'schema':schema}
    else:proposal=fixed_proposal
    library,tests=s.patch_functions(previous,proposal,schema,material)
    records,available=exercise(client,q['question'],schema,graph,library,tests,gold,metric,cache)
    s.save(folder/'function_patch.json',proposal);s.save(folder/'functions.json',library)
    s.save(folder/'function_tests.json',{'tests':records,'available_function_ids':[f['id'] for f in available]})
    trace=s.run_agent(client,ps['agent'],q['question'],schema,graph,cache,functions=available)
    s.save(folder/'agent_trace.json',trace)
    metrics=score(trace,gold,metric);s.save(folder/'evaluation.json',metrics)
    return {'graph':graph,'functions':library,'tests':records,'trace':trace,'metrics':metrics,'schema':schema}


def replay_probes(schema,functions,probes):
    """Deterministic function programs on previously verified, source-local fixtures."""
    lookup={f['id']:f for f in functions};failures=[]
    for probe in probes:
        try:
            output=s.run_function(lookup[probe['function_id']],probe['arguments'],schema,probe['graph'])
            a,b=output['value'],probe['value']
            equal=Decimal(str(a))==Decimal(str(b)) if output['kind']=='numeric' else a==b
            if not equal:raise ValueError('Previously verified function output changed')
        except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
            failures.append({'question_id':probe['question_id'],'function_id':probe['function_id'],'error':str(exc)[:800]})
    return failures


from decimal import Decimal


def schema_logic(schema,folder):
    folder.mkdir(parents=True,exist_ok=True)
    s.export_schema(schema,folder/'schema.owl')
    report=reason(folder/'schema.owl');s.save(folder/'logical_validation.json',report)
    return report['status']=='passed'


def train(output,indices):
    sources,questions,gold,metric=load_inputs();ps=prompts()
    output.mkdir(parents=True,exist_ok=True)
    manifest={'version':'function-pipeline-v4','indices':indices,'independent_requirements_module':False,
        'exposed_agent_actions':['call_function','finish','abstain'],'initial_schema':'empty','initial_functions':'empty',
        'source_policy':'Draft headers+3rows+text; Build full current source without question/gold',
        'prompt_hashes':{n:s.digest(v) for n,v in ps.items()},'max_joint_repairs':1,
        'implementation':inference_protocol()}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Changed protocol; choose a fresh output directory')
    s.save(output/'manifest.json',manifest)
    env=dict(dotenv_values(ROOT/'.env'));env['LLM_MAX_TOKENS']='16000';client=ModelClient(env)
    schema=s.Schema().model_dump();functions=[];material={};probes=[];results=[];diagnoses=[]
    try:
        for n in indices:
            q=questions[n-1];source=sources[q['context_id']];material.update(s.source_material(source))
            folder=output/'questions'/f'{n:03d}';checkpoint=folder/'result.json'
            if checkpoint.exists():
                result=read(checkpoint)
                if result['previous_schema_sha256']!=s.digest(schema) or result['previous_functions_sha256']!=s.digest(functions):raise ValueError('Broken checkpoint chain')
                schema=read(folder/'schema_adopted.json');functions=read(folder/'functions_adopted.json')
                probes.extend(read(folder/'new_probes.json'));diagnoses.append(read(folder/'diagnosis.json'));results.append(result);continue
            print('TRAIN '+str(n),flush=True)
            previous_schema,previous_functions=deepcopy(schema),deepcopy(functions)
            s.save(folder/'input.json',{'question':q,'sampled_source':s.sampled_source(source)})
            draft_error=None
            try:
                draft,key=s.invoke(client,ps['draft'],{'question':q['question'],'sampled_source':s.sampled_source(source),
                    'previous_schema':schema,'previous_feedback':diagnoses[-1] if diagnoses else None},s.Patch,
                    lambda v:(s.patch_schema(schema,v,material) and v),output/'cache')
                current=s.patch_schema(schema,draft,material)
            except ValueError as exc:
                draft_error={'error_type':'SCHEMA_CONTRACT','detail':str(exc)}
                current=deepcopy(schema);s.save(folder/'draft_error.json',draft_error)
            s.save(folder/'schema_draft.json',current)
            if not schema_logic(current,folder/'draft'):
                raise ValueError('Draft logical validation failed; graph/function execution not allowed')
            initial=evaluate(client,ps,folder/'initial',q,source,current,functions,material,gold[q['id']],metric,output/'cache')
            execution=execution_index(initial,current)
            if draft_error:execution['schema_draft_error']=draft_error
            diagnosis,key=s.invoke(client,ps['judge'],{'question':q['question'],'source':source,'training_reference':gold[q['id']],
                'schema':current,'graph':initial['graph'],'functions':initial['functions'],'function_tests':initial['tests'],
                'agent_trace':initial['trace'],'evaluation':initial['metrics'],'binding_issues':binding_issues(current,initial['graph']),
                'operator_contracts':catalog(),'execution_index':execution},Diagnosis,lambda v:validate_diagnosis(v,material,execution),output/'cache')
            s.save(folder/'diagnosis.json',diagnosis);s.save(folder/'repair_routes.json',routes(diagnosis));diagnoses.append(diagnosis)
            final=initial;adopted_schema=current;adopted_functions=deepcopy(functions);candidate=None
            # Commit only full-query task-validated functions. Helpers remain candidates.
            passed={t['function_id'] for t in initial['tests'] if t.get('semantic_status')=='passed' and t['arguments'] is None}
            good={f['id']:f for f in initial['functions'] if f['id'] in passed and f['answer_ready']}
            proposed={f['id']:f for f in functions};proposed.update(good)
            if not replay_probes(current,list(proposed.values()),probes):adopted_functions=list(proposed.values())
            repairable=[i for i in diagnosis['issues'] if i['category']!='executor']
            if repairable:
                try:
                    def validate(v):
                        sc=s.patch_schema(current,v['schema_patch'],material)
                        check_function_proposal(initial['functions'],v['function_patch'],sc,material)
                        return v
                    patch,key=s.invoke(client,ps['repair'],{'question':q['question'],'source':source,
                        'schema':current,'graph':initial['graph'],'functions':initial['functions'],
                        'function_tests':initial['tests'],'agent_trace':initial['trace'],'diagnosis':diagnosis,
                        'training_reference':gold[q['id']],'operator_contracts':catalog()},Repair,validate,output/'cache')
                    candidate_schema=s.patch_schema(current,patch['schema_patch'],material)
                    s.save(folder/'repair_patch.json',patch);s.save(folder/'schema_candidate.json',candidate_schema)
                    logical=schema_logic(candidate_schema,folder/'candidate')
                    if logical:
                        candidate=evaluate(client,ps,folder/'candidate',q,source,candidate_schema,initial['functions'],material,
                            gold[q['id']],metric,output/'cache',fixed_proposal=patch['function_patch'],graph_feedback=patch['graph_feedback'])
                        regressions=replay_probes(candidate_schema,candidate['functions'],probes)
                        gate=acceptance_gate(current,candidate_schema,initial['graph'],candidate['graph'],initial['metrics'],candidate['metrics'],candidate['tests'],regressions,logical)
                        s.save(folder/'repair_gate.json',gate)
                        if gate['schema_status']=='adopted':adopted_schema=candidate_schema
                        if gate['function_status']=='adopted' and gate['schema_status'] in ('adopted','unchanged'):
                            passed={t['function_id'] for t in candidate['tests'] if t.get('semantic_status')=='passed' and t['arguments'] is None}
                            merged={f['id']:f for f in adopted_functions};merged.update({f['id']:f for f in candidate['functions'] if f['id'] in passed and f['answer_ready']})
                            adopted_functions=list(merged.values());final=candidate
                except (ValueError,KeyError,TypeError) as exc:
                    s.save(folder/'repair_error.json',{'type':type(exc).__name__,'detail':str(exc)[:2000]})
            # Schema changes must not silently break earlier committed function programs.
            old_failures=replay_probes(adopted_schema,adopted_functions,probes)
            if old_failures:
                s.save(folder/'pending_schema.json',adopted_schema);adopted_schema=previous_schema;adopted_functions=previous_functions
            used=final['trace'].get('answer_from_function')
            committed_versions={f['id']:s.digest(f) for f in adopted_functions}
            evaluated_versions={f['id']:s.digest(f) for f in final['functions']}
            if s.digest(final['schema'])!=s.digest(adopted_schema) or (used and committed_versions.get(used)!=evaluated_versions.get(used)):
                # Report the adopted kernel, not an unadopted candidate's answer.
                actual_graph,key,units=build_graph(client,ps['build'],source,adopted_schema,output/'cache')
                actual_trace=s.run_agent(client,ps['agent'],q['question'],adopted_schema,actual_graph,output/'cache',functions=adopted_functions)
                s.save(folder/'adopted_reanswer.json',actual_trace)
                final={**final,'schema':adopted_schema,'graph':actual_graph,'trace':actual_trace,
                       'metrics':score(actual_trace,gold[q['id']],metric)}
            schema,functions=adopted_schema,adopted_functions
            new=[]
            committed={f['id']:s.digest(f) for f in functions}
            for test in final['tests']:
                if test.get('semantic_status')!='passed' or test['arguments'] is not None:continue
                fn=next(f for f in final['functions'] if f['id']==test['function_id'])
                if committed.get(fn['id'])!=s.digest(fn):continue
                new.append({'question_id':q['id'],'function_id':fn['id'],'definition_sha256':s.digest(fn),
                    'arguments':test['parameter_extraction']['arguments'],'value':test['result']['value'],
                    'query':q['question'],'source':source,'gold':gold[q['id']],'graph':final['graph']})
            probes.extend(new);s.save(folder/'new_probes.json',new)
            s.save(folder/'schema_adopted.json',schema);s.save(folder/'functions_adopted.json',functions)
            result={'sequence':n,'question_id':q['id'],'context_id':source['context_id'],
                'previous_schema_sha256':s.digest(previous_schema),'previous_functions_sha256':s.digest(previous_functions),
                'initial':initial['metrics'],'final':final['metrics'],'issue_categories':[i['category'] for i in diagnosis['issues']],
                'runtime_blockers':runtime_blockers([diagnosis]),'candidate_preserved':candidate is not None,
                'committed_functions':len(functions)}
            s.save(checkpoint,result);results.append(result)
            s.save(output/'schema_final.json',schema);s.save(output/'functions_final.json',functions)
            s.export_schema(schema,output/'schema_final.owl')
            s.save(output/'probes.json',probes)
            summary={'status':'completed' if len(results)==len(indices) else 'running','completed':len(results),'expected':len(indices),
                'em':sum(r['final']['em'] for r in results)/len(results),'f1':sum(r['final']['f1'] for r in results)/len(results),
                'functions':len(functions),'runtime_incidents':runtime_blockers(diagnoses),
                'freeze_ready':bool(functions) and not runtime_blockers(diagnoses),'results':results}
            s.save(output/'summary.json',summary)
            print('DONE '+str(n)+' EM '+str(initial['metrics']['em'])+' -> '+str(final['metrics']['em'])+' F='+str(len(functions)),flush=True)
    finally:client.close()


def replay(training,output):
    """Freeze final S/F then rebuild training sources and test the full function route."""
    summary=read(training/'summary.json')
    if summary['status']!='completed' or not summary['freeze_ready']:raise ValueError('Training incomplete or runtime blockers; freezing refused')
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json');probes=read(training/'probes.json')
    output.mkdir(parents=True,exist_ok=True);ps=prompts()
    manifest={'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),'agent_actions':['call_function','finish','abstain'],
        'test_time_updates':False,'scope':'training replay, not held-out evaluation',**inference_protocol()}
    s.save(output/'manifest.json',manifest);s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    env=dict(dotenv_values(ROOT/'.env'));env['LLM_MAX_TOKENS']='16000';client=ModelClient(env)
    try:
        results=[]
        sources,questions,gold,metric=load_inputs()
        for n in read(training/'manifest.json')['indices']:
            q=questions[n-1];folder=output/'questions'/f'{n:03d}'
            graph,key,units=build_graph(client,ps['build'],sources[q['context_id']],schema,output/'cache')
            trace=s.run_agent(client,ps['agent'],q['question'],schema,graph,output/'cache',functions=functions)
            result={'sequence':n,'metrics':score(trace,gold[q['id']],metric)}
            s.save(folder/'graph.json',graph);s.save(folder/'agent_trace.json',trace);s.save(folder/'result.json',result);results.append(result)
            if s.digest(schema)!=manifest['schema_sha256'] or s.digest(functions)!=manifest['functions_sha256']:raise RuntimeError('Frozen resources changed')
        s.save(output/'summary.json',{'completed':len(results),'em':sum(r['metrics']['em'] for r in results)/len(results),
            'f1':sum(r['metrics']['f1'] for r in results)/len(results),'results':results,'scope':'training replay'})
    finally:client.close()


def infer(training,replayed,output):
    """Held-out entry point: require final-kernel training replay first; expose F only."""
    replay_summary=read(replayed/'summary.json');training_summary=read(training/'summary.json')
    if replay_summary['completed']!=len(read(training/'manifest.json')['indices']):raise ValueError('Final-kernel training replay incomplete')
    if not training_summary['freeze_ready']:raise ValueError('Unresolved runtime incidents or no validated functions')
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    replay_manifest=read(replayed/'manifest.json')
    if s.digest(schema)!=replay_manifest['schema_sha256'] or s.digest(functions)!=replay_manifest['functions_sha256']:
        raise ValueError('Kernel changed after training replay')
    protocol=inference_protocol()
    if any(replay_manifest.get(k)!=v for k,v in protocol.items()):
        raise ValueError('Inference implementation changed after training replay; replay the frozen kernel again')
    manifest={**replay_manifest,'scope':'previous15 development regression, not new independent test',
        'test_time_updates':False,**protocol}
    output.mkdir(parents=True,exist_ok=True)
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Frozen protocol changed; use fresh output')
    s.save(output/'manifest.json',manifest);s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    source_path=ROOT/'outputs/six_arm_35_15/prepared/inference'
    sources={r['context_id']:r for r in map(json.loads,(source_path/'sources.jsonl').read_text(encoding='utf-8').splitlines())}
    questions=list(map(json.loads,(source_path/'questions.jsonl').read_text(encoding='utf-8').splitlines()))
    raw_path=Path('D:/研究生/知识图谱/数据集/TAT-QA/dataset_raw/tatqa_dataset_test_gold.json')
    raw={r['table']['uid']:r for r in read(raw_path)};refs={}
    for spec in read(ROOT/'configs/six_arm_35_15.json')['inference']:
        for item in spec['questions']:
            record,=[q for q in raw[spec['uid']]['questions'] if q['order']==item['order']]
            refs[item['id']]={'kind':'original_tatqa','record':record}
    sys.path.insert(0,str(raw_path.parents[1]));metric=importlib.import_module('tatqa_metric')
    env=dict(dotenv_values(ROOT/'.env'));env['LLM_MAX_TOKENS']='16000';client=ModelClient(env);ps=prompts();results=[]
    try:
        for n,q in enumerate(questions,1):
            folder=output/'questions'/f'{n:03d}'
            if (folder/'result.json').exists():results.append(read(folder/'result.json'));continue
            print('TEST '+str(n),flush=True)
            try:
                graph,key,units=build_graph(client,ps['build'],sources[q['context_id']],schema,output/'cache')
                s.save(folder/'graph.json',{'context_id':q['context_id'],**graph});s.save(folder/'source_units.json',units)
                trace=s.run_agent(client,ps['agent'],q['question'],schema,graph,output/'cache',functions=functions)
            except ValueError as exc:
                trace={'events':[],'answer':None,'abstained':True,'reason':'inference_validation_failure','error':str(exc),'support':[]}
            s.save(folder/'agent_trace.json',trace)
            result={'sequence':n,'question_id':q['id'],'metrics':score(trace,refs[q['id']],metric)}
            s.save(folder/'result.json',result);results.append(result)
            if s.digest(schema)!=manifest['schema_sha256'] or s.digest(functions)!=manifest['functions_sha256']:raise RuntimeError('Frozen kernel mutation')
            s.save(output/'summary.json',{'completed':len(results),'expected':15,
                'em':sum(r['metrics']['em'] for r in results)/15 if len(results)==15 else None,
                'f1':sum(r['metrics']['f1'] for r in results)/15 if len(results)==15 else None,
                'exposed_actions':['call_function','finish','abstain'],'results':results})
    finally:client.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--stage',choices=['train','replay','infer'],default='train')
    parser.add_argument('--indices',default='1,2,12,34');parser.add_argument('--output',type=Path,default=ROOT/'outputs/function_pipeline_v4_pilot')
    parser.add_argument('--training',type=Path,default=ROOT/'outputs/function_pipeline_v4_pilot')
    parser.add_argument('--replayed',type=Path,default=None);args=parser.parse_args()
    if args.stage=='train':train(args.output,[int(n) for n in args.indices.split(',')])
    elif args.stage=='replay':replay(args.training,args.output)
    else:infer(args.training,args.replayed or args.training.with_name(args.training.name+'_replay'),args.output)
