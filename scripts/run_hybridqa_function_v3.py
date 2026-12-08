"""V2: explicit round requirements and parameterized reusable function synthesis."""
import argparse
from copy import deepcopy
import importlib
import json
from pathlib import Path
import sys
from dotenv import dotenv_values
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.graph_policy_v3 import build_graph
from fibo_hybridqa.frozen_function_agent import call_from_question
from fibo_hybridqa.schema_function_agent_v5 import run_agent
from fibo_hybridqa.owl_export_v3_policy import export_schema,export_graph
from fibo_hybridqa.operator_contracts import catalog
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.judge_v4 import (Diagnosis,Repair,validate_diagnosis,routes,acceptance_gate,runtime_blockers)
from fibo_hybridqa.judge_v4 import execution_index
from fibo_hybridqa.acceptance_policy_v3 import acceptance_gate
from experiment_data_hybridqa_v1 import ROOT,EXPERIMENT,PREPARED,load_inputs,score,read,sha,role_environment,model_roles,answer_contract
from fibo_hybridqa.hybridqa_data import sampled_source
from fibo_hybridqa.reasoner_policy_v3 import reason

from fibo_hybridqa.requirements_v2 import (coverage_report, validate_portability, portability_report)

from fibo_hybridqa.requirements_v3 import analyze, Draft, Repair as RequirementRepair, validate_draft
from fibo_hybridqa import schema_policy_v3 as policy

EXPERIMENT=ROOT/'outputs/hybridqa_football_tbox_v3'
TASK_DESCRIPTION='Answer questions over one Wikipedia table and its linked text using source-grounded entities, relations and attributes. Resolve cross-source identity, preserve query constraints, and return the requested name/date/place/value using the learned Schema and reusable composed functions.'
PROMPTS=ROOT/'prompts/function_pipeline_hybridqa_v3'


def prompts():return {n:(PROMPTS/f'{n}.md').read_text(encoding='utf-8') for n in ('requirements','draft','build','compose','agent','judge','repair')}


def inference_protocol():
    names=['sequential_schema_v4.py','operator_contracts.py','function_models_v4.py',
           'oak_runtime_v4.py','frozen_function_agent.py','schema_function_agent_v5.py','graph_bindings_v4.py',
           'requirements_v2.py','requirements_v3.py','schema_policy_v3.py','acceptance_policy_v3.py','reasoner_policy_v3.py','graph_policy_v3.py','owl_export_v3_policy.py','source_units_v4.py','source_units_hybridqa_v3.py','hybridqa_data.py','judge_v4.py','model_client_v4.py','owl_export_v5.py']
    paths=[ROOT/'src/fibo_hybridqa'/n for n in names]+[Path(__file__),Path(__file__).parent/'experiment_data_hybridqa_v1.py']
    return {'local_qb_sha256':policy.qb_packet()['sha256'],'code_sha256':{str(f.relative_to(ROOT)):sha(f) for f in paths},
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


def _evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,
             feedback=None,fixed_proposal=None,graph_feedback=None,requirements=None):
    graph,key,units=build_graph(client,ps['build'],source,schema,cache,repair_feedback=graph_feedback)
    s.save(folder/'source_units.json',units)
    s.save(folder/'graph.json',{'context_id':source['context_id'],'schema_sha256':s.digest(schema),**graph})
    export_graph(schema,graph,folder/'graph.ttl')
    if fixed_proposal is None:
        try:
            proposal,key=s.invoke(client,ps['compose'],{'question':q['question'],'schema':schema,'graph':graph,
                'previous_functions':previous,'previous_feedback':feedback,'requirements':requirements,'qb_vocabulary':policy.qb_packet(),'answer_contract':answer_contract(),
                'operator_contracts':catalog()},s.FunctionPatch,
                lambda v:validate_portability(check_function_proposal(previous,v,schema,material),graph),cache)
        except ValueError as exc:
            tests=[{'function_id':'synthesis_failed','arguments':None,'purpose':'Current task program did not pass contract validation',
                'answers_question':True,'status':'failed','semantic_status':'failed','error':str(exc),'function_trace':[]}]
            trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':'function_compilation_failed'}
            metrics=score(trace,gold,metric)
            s.save(folder/'function_tests.json',{'tests':tests,'available_function_ids':[]})
            s.save(folder/'functions.json',previous);s.save(folder/'agent_trace.json',trace);s.save(folder/'evaluation.json',metrics)
            return {'graph':graph,'functions':previous,'tests':tests,'trace':trace,'metrics':metrics,'schema':schema}
    else:proposal=fixed_proposal
    validate_portability(proposal,graph)
    s.save(folder/'function_portability.json',portability_report(proposal,graph))
    library,tests=s.patch_functions(previous,proposal,schema,material)
    records,available=exercise(client,q['question'],schema,graph,library,tests,gold,metric,cache)
    s.save(folder/'function_patch.json',proposal);s.save(folder/'functions.json',library)
    s.save(folder/'function_tests.json',{'tests':records,'available_function_ids':[f['id'] for f in available]})
    trace=run_agent(client,ps['agent'],q['question'],schema,graph,cache,functions=available)
    s.save(folder/'agent_trace.json',trace)
    metrics=score(trace,gold,metric);s.save(folder/'evaluation.json',metrics)
    return {'graph':graph,'functions':library,'tests':records,'trace':trace,'metrics':metrics,'schema':schema}



def failed_evaluation(folder,schema,functions,gold,metric,error,phase):
    graph={'entities':[],'object_facts':[],'data_facts':[],'issues':[str(error)],'quarantined':[],'binding_issues':[]}
    trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':phase,'error':str(error)[:2400]}
    tests=[{'function_id':phase,'arguments':None,'answers_question':True,'status':'failed','semantic_status':'failed','error':str(error)[:2400],'function_trace':[]}]
    metrics=score(trace,gold,metric)
    s.save(folder/'graph.json',graph);s.save(folder/'agent_trace.json',trace);s.save(folder/'evaluation.json',metrics)
    s.save(folder/'stage_error.json',{'phase':phase,'error_type':type(error).__name__,'detail':str(error)[:2400]})
    return {'graph':graph,'functions':functions,'tests':tests,'trace':trace,'metrics':metrics,'schema':schema}


def evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,**kwargs):
    try:return _evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,**kwargs)
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
        return failed_evaluation(folder,schema,previous,gold,metric,exc,'build_or_evaluation_validation_failed')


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
    export_schema(schema,folder/'schema.owl')
    report=reason(folder/'schema.owl');s.save(folder/'logical_validation.json',report)
    return report['status']=='passed'


def train(output,indices,allow_engineering_update=False):
    sources,questions,gold,metric=load_inputs();ps=prompts()
    output.mkdir(parents=True,exist_ok=True)
    manifest={'version':'hybridqa-tbox-v3','indices':indices,'independent_requirements_module':True,'task_description':TASK_DESCRIPTION,'function_portability_guard':True,'tbox_only':True,'local_qb':policy.qb_packet(),
        'exposed_agent_actions':['call_function','finish','abstain'],'initial_schema':'empty','initial_functions':'empty',
        'agent_inputs':['question','schema','function_specs','history'],
        'source_policy':'Draft explicit header+3rows+linked text; Build full current table+linked text without question/gold',
        'prompt_hashes':{n:s.digest(v) for n,v in ps.items()},'max_joint_repairs':1,
        'implementation':inference_protocol(),'model_roles':model_roles(),
        'selection_manifest_sha256':sha(PREPARED/'selection_manifest.json'),'fibo_enabled':False}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:
        old_manifest=read(output/'manifest.json')
        old_settings={k:v for k,v in old_manifest.items() if k!='implementation'}
        new_settings={k:v for k,v in manifest.items() if k!='implementation'}
        if not allow_engineering_update or old_settings!=new_settings or (EXPERIMENT/'test/manifest.json').exists():
            raise ValueError('Changed protocol; choose a fresh output directory')
        s.save(output/'implementation_revisions'/(s.digest(old_manifest)+'.json'),old_manifest)
    s.save(output/'manifest.json',manifest)
    env=role_environment('main');client=ModelClient(env)
    judge_client=ModelClient(role_environment('judge'))
    schema=policy.Schema().model_dump();functions=[];material={};probes=[];results=[];diagnoses=[]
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
            s.save(folder/'input.json',{'question':q,'sampled_source':sampled_source(source)})
            try:
                requirements,key=analyze(client,ps['requirements'],TASK_DESCRIPTION,q['question'],source,output/'cache')
            except (ValueError,KeyError,TypeError) as exc:
                s.save(folder/'requirements_error.json',{'error_type':type(exc).__name__,'detail':str(exc)[:2400]})
                raise
            s.save(folder/'requirements.json',{'question_id':q['id'],'context_id':source['context_id'],'request_key':key,'requirements':requirements})
            coverage=[]
            draft_error=None
            try:
                draft,key=s.invoke(client,ps['draft'],{'question':q['question'],'sampled_source':sampled_source(source),
                    'requirements':requirements,'qb_vocabulary':policy.qb_packet(),'previous_schema':schema,'previous_feedback':diagnoses[-1] if diagnoses else None},Draft,
                    lambda v:validate_draft(v,schema,requirements,material,sampled_source(source)),output/'cache')
                coverage=draft['coverage']
                s.save(folder/'schema_draft_patch.json',draft)
                current=policy.patch_schema(schema,draft['schema_patch'],material,sampled_source(source))
            except ValueError as exc:
                draft_error={'error_type':'SCHEMA_CONTRACT','detail':str(exc)}
                current=deepcopy(schema);s.save(folder/'draft_error.json',draft_error)
            requirement_coverage=coverage_report(requirements,current,coverage) if coverage else {'error':'Draft failed; requirements not mapped','all_required_covered':False,'semantics_verified':False}
            s.save(folder/'requirement_coverage.json',requirement_coverage)
            s.save(folder/'schema_draft.json',current)
            logical_ok=schema_logic(current,folder/'draft')
            if logical_ok:
                initial=evaluate(client,ps,folder/'initial',q,source,current,functions,material,gold[q['id']],metric,output/'cache',requirements=requirements)
            else:
                initial=failed_evaluation(folder/'initial',current,functions,gold[q['id']],metric,ValueError('Draft OWL logic not passed'),'schema_logic_failed')
            execution=execution_index(initial,current)
            # These are execution references, never original-source addresses.
            # Expose explicit aliases because the Judge sometimes cites graph
            # diagnostics / the entire trace rather than a particular step.
            execution['graph_issues']={'issues':initial['graph'].get('issues',[]),
                'build_feedback':initial['graph'].get('build_feedback',[]),
                'quarantined':initial['graph'].get('quarantined',[])}
            execution['agent_trace']=initial['trace']
            for group,elements in current.items():
                for element in elements:
                    execution['schema:'+element['id']]={'group':group,'id':element['id'],'label':element['label']}
            for fn in initial['functions']:
                execution['function:'+fn['id']]={'id':fn['id'],'description':fn['description']}
            if draft_error:execution['schema_draft_error']=draft_error
            def checked_diagnosis(value):
                invalid={e['source_id'] for issue in value['issues'] for e in issue['evidence'] if e['source_id'] not in material}
                if invalid:
                    raise ValueError('Evidence source_id is not a real source: '+repr(sorted(invalid))+'. Schema/function definitions must use execution_refs, e.g. schema:<element_id> or function:<function_id>, NOT evidence. Evidence only quotes original source IDs. Use keys in execution_index.')
                return validate_diagnosis(value,material,execution)
            diagnosis,key=s.invoke(judge_client,ps['judge'],{'question':q['question'],'source':source,'training_reference':gold[q['id']],
                'requirements':requirements,'requirement_coverage':requirement_coverage,'qb_vocabulary':policy.qb_packet(),
                'schema':current,'graph':initial['graph'],'functions':initial['functions'],'function_tests':initial['tests'],
                'agent_trace':initial['trace'],'evaluation':initial['metrics'],'binding_issues':binding_issues(current,initial['graph']),'constraint_issues':initial['graph'].get('constraint_issues',[]),
                'operator_contracts':catalog(),'execution_index':execution,
                'issue_category_policy':{
                    'allowed_values':['schema','graph','function_coverage','function','slots','executor','answer_output'],
                    'warning':'agent_trace, graph_issues, function_tests and evaluation are EXECUTION REFERENCE keys, never issue categories. Classify the underlying cause using exactly one allowed value.',
                    'abstention':'If the agent abstains, inspect why: missing callable function is function_coverage; missing instance facts is graph; wrong slot binding is slots. Do not invent an agent_trace category.'},
                'citation_policy':{
                    'evidence':'ONLY literal original table/paragraph quotes with their provided full source IDs.',
                    'execution_refs':'Use keys from execution_index, including graph_issues, agent_trace, test:0, schema:<id> and function:<id>.',
                    'forbidden_evidence_source_ids':['agent_trace','graph_issues','schema','function_tests','evaluation'],
                    'example_runtime_issue_citation':{'execution_refs':['graph_issues','test:0'],'evidence':[]},
                    'warning':'Never put an execution key into evidence.source_id. Empty evidence is valid when execution_refs is nonempty.'}},Diagnosis,checked_diagnosis,output/'cache'/'judge')
            s.save(folder/'diagnosis_model.json',model_roles()['judge']);s.save(folder/'diagnosis.json',diagnosis);s.save(folder/'repair_routes.json',routes(diagnosis));diagnoses.append(diagnosis)
            final=initial;adopted_schema=current if logical_ok else previous_schema;adopted_functions=deepcopy(functions);candidate=None
            # Commit only full-query task-validated functions. Helpers remain candidates.
            passed={t['function_id'] for t in initial['tests'] if t.get('semantic_status')=='passed' and t['arguments'] is None}
            good={f['id']:f for f in initial['functions'] if f['id'] in passed and f['answer_ready']}
            proposed={f['id']:f for f in functions};proposed.update(good)
            if logical_ok and not initial['graph'].get('constraint_issues') and not replay_probes(current,list(proposed.values()),probes):adopted_functions=list(proposed.values())
            repairable=[i for i in diagnosis['issues'] if i['category']!='executor']
            if repairable:
                try:
                    def validate(v):
                        sc=policy.patch_schema(current,v['schema_patch'],material,sampled_source(source))
                        validate_portability(check_function_proposal(initial['functions'],v['function_patch'],sc,material),initial['graph'])
                        report=coverage_report(requirements,sc,v['requirement_coverage'])
                        if any(c['status']=='invalid_binding' for c in report['checks']):raise ValueError('Invalid repaired requirement coverage')
                        return v
                    patch,key=s.invoke(client,ps['repair'],{'question':q['question'],'source':source,
                        'requirements':requirements,'requirement_coverage':requirement_coverage,'qb_vocabulary':policy.qb_packet(),
                'schema':current,'graph':initial['graph'],'functions':initial['functions'],
                        'function_tests':initial['tests'],'agent_trace':initial['trace'],'diagnosis':diagnosis,
                        'training_reference':gold[q['id']],'operator_contracts':catalog()},RequirementRepair,validate,output/'cache')
                    candidate_schema=policy.patch_schema(current,patch['schema_patch'],material,sampled_source(source))
                    s.save(folder/'repair_patch.json',patch);s.save(folder/'schema_candidate.json',candidate_schema)
                    logical=schema_logic(candidate_schema,folder/'candidate')
                    if logical:
                        candidate=evaluate(client,ps,folder/'candidate',q,source,candidate_schema,initial['functions'],material,
                            gold[q['id']],metric,output/'cache',fixed_proposal=patch['function_patch'],graph_feedback=patch['graph_feedback'],requirements=requirements)
                        regressions=replay_probes(candidate_schema,candidate['functions'],probes)
                        gate=acceptance_gate(current,candidate_schema,initial['graph'],candidate['graph'],initial['metrics'],candidate['metrics'],candidate['tests'],regressions,logical)
                        s.save(folder/'repair_gate.json',gate)
                        if gate['schema_status']=='adopted':
                            adopted_schema=candidate_schema
                            coverage=patch['requirement_coverage']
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
                actual_trace=run_agent(client,ps['agent'],q['question'],adopted_schema,actual_graph,output/'cache',functions=adopted_functions)
                s.save(folder/'adopted_reanswer.json',actual_trace)
                final={**final,'schema':adopted_schema,'graph':actual_graph,'trace':actual_trace,
                       'metrics':score(actual_trace,gold[q['id']],metric)}
            schema,functions=adopted_schema,adopted_functions
            s.save(folder/'requirement_coverage_adopted.json',coverage_report(requirements,schema,coverage) if coverage else requirement_coverage)
            s.save(folder/'graph_adopted.json',{'context_id':source['context_id'],'schema_sha256':s.digest(schema),**final['graph']})
            export_graph(schema,final['graph'],folder/'graph_adopted.ttl')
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
                'judge_model':judge_client.env['OPENAI_MODEL'],'draft_logic_passed':logical_ok,
                'runtime_blockers':runtime_blockers([diagnosis]),'candidate_preserved':candidate is not None,
                'committed_functions':len(functions)}
            s.save(checkpoint,result);results.append(result)
            s.save(output/'schema_final.json',schema);s.save(output/'functions_final.json',functions)
            export_schema(schema,output/'schema_final.owl')
            s.save(output/'probes.json',probes)
            summary={'status':'completed' if len(results)==len(indices) else 'running','completed':len(results),'expected':len(indices),
                'em':sum(r['final']['em'] for r in results)/len(results),'f1':sum(r['final']['f1'] for r in results)/len(results),
                'functions':len(functions),'runtime_incidents':runtime_blockers(diagnoses),
                'freeze_ready':bool(functions) and not runtime_blockers(diagnoses),'results':results}
            s.save(output/'summary.json',summary)
            print('DONE '+str(n)+' EM '+str(initial['metrics']['em'])+' -> '+str(final['metrics']['em'])+' F='+str(len(functions)),flush=True)
    finally:
        client.close();judge_client.close()


def frozen_run(training,output,split):
    summary=read(training/'summary.json')
    if summary['status']!='completed' or not summary['freeze_ready']:raise ValueError('Training incomplete or unresolved runtime blockers')
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    output.mkdir(parents=True,exist_ok=True);ps=prompts();sources,questions,gold,metric=load_inputs(split)
    manifest={'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),
        'agent_actions':['call_function','finish','abstain'],'agent_inputs':['question','schema','function_specs','history'],'test_time_updates':False,'fibo_enabled':False,
        'scope':'final-schema training replay' if split=='train' else 'previously evaluated dev15; diagnostic comparison only',
        'split':split,'selection_manifest_sha256':sha(PREPARED/'selection_manifest.json'),
        'model_roles':model_roles(),**inference_protocol()}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Frozen protocol changed; do not mix output versions')
    s.save(output/'manifest.json',manifest);s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    client=ModelClient(role_environment('main'));results=[]
    try:
        for n,q in enumerate(questions,1):
            folder=output/'questions'/f'{n:03d}'
            if (folder/'result.json').exists():results.append(read(folder/'result.json'));continue
            print(('REPLAY' if split=='train' else 'TEST')+' '+str(n),flush=True)
            try:
                graph,key,units=build_graph(client,ps['build'],sources[q['context_id']],schema,output/'cache')
                s.save(folder/'source_units.json',units)
                trace=run_agent(client,ps['agent'],q['question'],schema,graph,output/'cache',functions=functions)
            except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
                graph={'entities':[],'object_facts':[],'data_facts':[],'issues':[str(exc)[:2400]],'quarantined':[],'binding_issues':[]}
                trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':'frozen_validation_failure','error':str(exc)[:2400]}
            s.save(folder/'graph.json',{'context_id':q['context_id'],'schema_sha256':s.digest(schema),**graph})
            export_graph(schema,graph,folder/'graph.ttl');s.save(folder/'agent_trace.json',trace)
            result={'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
                'metrics':score(trace,gold[q['id']],metric)}
            s.save(folder/'result.json',result);results.append(result)
            if s.digest(schema)!=manifest['schema_sha256'] or s.digest(functions)!=manifest['functions_sha256']:raise RuntimeError('Frozen kernel mutation')
            s.save(output/'summary.json',{'status':'completed' if len(results)==len(questions) else 'running',
                'completed':len(results),'expected':len(questions),'em':sum(r['metrics']['em'] for r in results)/len(results),
                'f1':sum(r['metrics']['f1'] for r in results)/len(results),'results':results,'scope':manifest['scope']})
        # Write summary even when every checkpoint was already complete.
        s.save(output/'summary.json',{'status':'completed','completed':len(results),'expected':len(questions),
            'em':sum(r['metrics']['em'] for r in results)/len(results),'f1':sum(r['metrics']['f1'] for r in results)/len(results),
            'results':results,'scope':manifest['scope']})
    finally:client.close()


def infer(training,replayed,output):
    replay_summary=read(replayed/'summary.json')
    if replay_summary['status']!='completed' or replay_summary['completed']!=35:raise ValueError('Final-schema train replay incomplete')
    manifest=read(replayed/'manifest.json')
    if any(manifest.get(k)!=v for k,v in inference_protocol().items()):raise ValueError('Implementation changed after replay')
    if s.digest(read(training/'schema_final.json'))!=manifest['schema_sha256'] or s.digest(read(training/'functions_final.json'))!=manifest['functions_sha256']:
        raise ValueError('Schema/functions changed after replay')
    frozen_run(training,output,'test')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--stage',choices=['train','replay','infer'],default='train')
    parser.add_argument('--output',type=Path,default=None)
    parser.add_argument('--training',type=Path,default=EXPERIMENT/'train')
    parser.add_argument('--replayed',type=Path,default=EXPERIMENT/'train_replay')
    parser.add_argument('--indices',type=int,nargs='+',default=list(range(1,36)),help='Training sequence IDs (1-35); subset runs are pilots, not the full benchmark')
    parser.add_argument('--resume-engineering-fix',action='store_true');args=parser.parse_args()
    if len(set(args.indices))!=len(args.indices) or any(i<1 or i>35 for i in args.indices):parser.error('indices must be unique training IDs in 1-35')
    if args.stage=='train':train(args.output or EXPERIMENT/'train',args.indices,args.resume_engineering_fix)
    elif args.stage=='replay':frozen_run(args.training,args.output or EXPERIMENT/'train_replay','train')
    else:infer(args.training,args.replayed,args.output or EXPERIMENT/'test')
