"""Train a versioned domain schema and a library of tested programs together."""
import argparse
from copy import deepcopy
import importlib
import json
from pathlib import Path
import sys
from dotenv import dotenv_values
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.graph_policy_v6 import build_graph, enrich
from fibo_hybridqa.frozen_function_agent import call_from_question
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from fibo_hybridqa.owl_export_v4_policy import export_schema,export_graph
from fibo_hybridqa.matching_policy_v6 import catalog
from fibo_hybridqa.grounding_patterns_v6 import compose_grounding_context
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.graph_quality_v6 import assess_graph_quality,freeze_readiness,graph_quality_passed
from fibo_hybridqa.judge_v4 import (Diagnosis,Repair,validate_diagnosis,routes,runtime_blockers)
from fibo_hybridqa.judge_v4 import execution_index
from fibo_hybridqa.domain_kernel_v6 import domain_sample as sampled_source, guard_schema, transition, useful
from fibo_hybridqa.domain_graph_v6 import coverage_record
from fibo_hybridqa.schema_impact_v6 import ImpactObserver
from fibo_hybridqa.function_catalog_policy_v6 import (check_proposal,exercise as execute_tests,select_catalog,compatible_catalog)
from fibo_hybridqa.auto_decomposition_catalog_v6 import decompose_admitted
from fibo_hybridqa.function_catalog_policy_v6 import accepted_execution_tests
from fibo_hybridqa.ontology_evaluation_v6 import review as review_ontology, partition, stop_receipt, suggestion_application
from experiment_data_hybridqa_v1 import ROOT,EXPERIMENT,PREPARED,load_inputs,score,read,sha,role_environment,model_roles,answer_contract
from fibo_hybridqa.candidate_review_v6 import audit as candidate_audit
from fibo_hybridqa.reasoner_policy_v3 import reason

from fibo_hybridqa.requirements_v2 import (validate_portability, portability_report)
from fibo_hybridqa.coverage_policy_v6 import coverage_report,require_valid_references
from fibo_hybridqa.oak_runtime_v6 import run_function

from fibo_hybridqa.requirements_v6 import analyze, Draft, Repair as RequirementRepair, validate_draft
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import domain_requirements_v6 as domain

EXPERIMENT=ROOT/'outputs/hybridqa_football_robust_v6'
TASK_DESCRIPTION='Answer questions over one Wikipedia table and its linked text using source-grounded entities, relations and attributes. Resolve cross-source identity, preserve query constraints, and return the requested name/date/place/value using the learned Schema and reusable composed functions.'
PROMPTS=ROOT/'prompts/function_pipeline_hybridqa_v6'


def prompts():
    from fibo_hybridqa.temporal_profile_v6 import guidance
    return {n:(PROMPTS/f'{n}.md').read_text(encoding='utf-8')+guidance(n)
            for n in ('requirements','draft','build','compose','agent','judge','repair')}


def domain_protocol(indices, size):
    if not size:
        return {}
    modules = ('domain_requirements_v6.py','requirements_study_v6.py','requirement_paths_v6.py',
               'requirements_v6.py','requirements_v2.py','domain_kernel_v6.py','coverage_policy_v6.py')
    return {'domain_requirements':{'batches':domain.batches(indices,size),'batch_size':size,
            'prompt_sha256':sha(PROMPTS/'domain_requirements.md'),
            'module_sha256':{name:sha(ROOT/'src/fibo_hybridqa'/name) for name in modules}}}


def inference_protocol():
    names=['query_bindings_v6.py','joint_schema_v6.py','domain_kernel_v6.py','domain_graph_v6.py','football_paths_v6.py','bridge_audit_v6.py','auto_decomposition_catalog_v6.py',
           'pipeline_decomposition_v6.py','candidate_review_v6.py','candidate_evidence_v6.py','test_bindings_v6.py','relation_scope_v6.py','review_packet_v6.py','grounding_v6.py','program_contract_v6.py','typed_composition_v6.py','function_composer_v6.py','function_specialization_v6.py','temporal_profile_v6.py','temporal_foundation_v6.py','temporal_function_contract_v6.py','schema_compatibility_v6.py','slot_candidates_v6.py','matching_policy_v6.py','function_semantic_audit_v6.py','grounding_patterns_v6.py','ontology_evaluation_v6.py','coverage_policy_v6.py','graph_identity_v6.py','graph_quality_v6.py','physical_units_v6.py','function_calls_v6.py','schema_arguments_v6.py','oak_runtime_v6.py','function_catalog_policy_v6.py','paper_function_agent_v6.py','paper_acceptance_v1.py','sequential_schema_v4.py','operator_contracts.py','function_models_v4.py',
           'prompt_templates_v6.py','segmented_graph_v6.py','graph_build_review_v6.py','graph_coverage_v6.py','graph_execution_policy_v6.py','temporal_graph_feedback_v6.py','oak_runtime_v4.py','frozen_function_agent.py','schema_function_agent_v5.py','graph_bindings_v4.py',
           'requirements_v2.py','requirements_v6.py','schema_policy_v6.py','acceptance_policy_v3.py','reasoner_policy_v3.py','graph_policy_v6.py','owl_export_v4_policy.py','source_units_v4.py','source_units_hybridqa_v6.py','hybridqa_data.py','judge_v4.py','model_client_v4.py','owl_export_v5.py']
    paths=[ROOT/'src/fibo_hybridqa'/n for n in names]+[Path(__file__),Path(__file__).parent/'experiment_data_hybridqa_v1.py']
    from fibo_hybridqa.prompt_templates_v6 import manifest as prompt_manifest
    return {'data_cube_enabled':False,'code_sha256':{str(f.relative_to(ROOT)):sha(f) for f in paths},
            'prompts':{**{n:sha(PROMPTS/f'{n}.md') for n in ('build','units','agent')},
                       'temporal_profile':sha(ROOT/'prompts/temporal_profile_v6.md'), **prompt_manifest()}}


def draft_schema(client,prompt,question,source,requirements,schema,feedback,material,cache,guidance):
    sample=sampled_source(source)
    def validate(v):
        if guidance:
            domain.guard_evidence(schema,v['schema_patch'],source)
        value=validate_draft(v,schema,requirements,material,sample)
        guard_schema(schema,policy.patch_schema(schema,value['schema_patch'],material,sample))
        return value
    contract=domain.bound_contract(Draft,requirements,'coverage') if guidance else Draft
    return s.invoke(client,prompt+(domain.GUIDANCE+domain.DRAFT if guidance else ''),
                    {**guidance,'question':question,'sampled_source':sample,'requirements':requirements,
                     'previous_schema':schema,'previous_feedback':feedback},contract,validate,cache)


def check_function_proposal(previous,proposal,schema,material):
    if proposal.get('remove_ids'):
        raise ValueError('Function retirement requires an explicit domain migration')
    return check_proposal(previous,proposal,schema,material)


def validate_execution_references(value,execution):
    invalid=sorted({ref for issue in value['issues'] for ref in issue['execution_refs'] if ref not in execution})
    if invalid:
        raise ValueError('Unknown execution_refs: '+repr(invalid)+'. Use ONLY these exact execution_index keys: '+repr(sorted(execution)))
    return value


def apply_graph_quality(folder,schema,graph,coverage=None):
    quality=assess_graph_quality(schema,graph,coverage)
    graph['graph_quality']=quality
    s.save(folder/'graph_quality.json',quality)
    return quality


def _evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,
             feedback=None,fixed_proposal=None,requirements=None,coverage=None,base_graph=None,evidence_config=None):
    prior_audit = (base_graph or {}).get('construction_quality', {}).get('domain_audit', {})
    options = {'recheck': prior_audit['source_recheck']} if prior_audit.get('source_recheck') else {}
    graph,key,units=build_graph(client,ps['build'],source,schema,cache,**options)
    apply_graph_quality(folder,schema,graph,coverage)
    if 'table' in source:
        audit = coverage_record(schema,source,graph,coverage,requirements)
        if (requirements or {}).get('competency'):
            audit['focus']['competency_audit']=domain.audit(source,schema,graph,requirements,coverage)
        s.save(folder/'domain_coverage.json', audit)
        graph.setdefault('construction_quality', {})['domain_audit'] = audit['focus']
    s.save(folder/'source_units.json',units)
    s.save(folder/'graph.json',{'context_id':source['context_id'],'schema_sha256':s.digest(schema),**graph})
    export_graph(schema,graph,folder/'graph.ttl')
    if fixed_proposal is None:
        try:
            proposal,key=s.invoke(client,ps['compose'],{'question':q['question'],'schema':schema,'graph':graph,
                'previous_functions':previous,'previous_feedback':feedback,'requirements':requirements,'answer_contract':answer_contract(),
                'operator_contracts':catalog(include_bindings=True),'grounding_context':compose_grounding_context(schema,coverage)},s.FunctionPatch,
                lambda v:validate_portability(check_function_proposal(previous,v,schema,material),graph),cache)
        except ValueError as exc:
            tests=[{'function_id':'synthesis_failed','arguments':None,'purpose':'Current task program did not pass contract validation',
                'answers_question':True,'status':'failed','error':str(exc),'function_trace':[]}]
            retained,rejected=compatible_catalog(previous,schema,material)
            trace=run_agent(client,ps['agent'],q['question'],schema,graph,cache,functions=retained)
            evidence_review=candidate_audit(q['question'],source,graph,retained,trace,folder,evidence_config)
            metrics=score(trace,gold,metric)
            s.save(folder/'function_tests.json',{'tests':tests,'available_function_ids':[f['id'] for f in retained]})
            s.save(folder/'catalog_validation.json',{'acceptance_basis':'supported_execution_v1','proposal_error':str(exc),
                'incompatible_retained_functions':rejected,'validated_function_ids':[f['id'] for f in retained]})
            s.save(folder/'functions.json',retained);s.save(folder/'agent_trace.json',trace);s.save(folder/'evaluation.json',metrics)
            return {'graph':graph,'functions':retained,'tests':tests,'trace':trace,'metrics':metrics,
                    'schema':schema,'source_units':units,'candidate_evidence':evidence_review}
    else:proposal=check_function_proposal(previous,fixed_proposal,schema,material)
    validate_portability(proposal,graph)
    s.save(folder/'function_portability.json',portability_report(proposal,graph))
    library,tests=s.patch_functions(previous,proposal,schema,material)
    # Always exercise query-derived answer tools through the actual slot path.
    for fn in proposal['upsert']:
        required=[p for p in fn['parameters'] if p.get('required',True)]
        if fn.get('answer_ready',True) and all(p.get('slot') for p in required) and not any(t['function_id']==fn['id'] and t.get('arguments') is None for t in tests):
            tests.append({'function_id':fn['id'],'arguments':None,'purpose':'Required query binding and execution test','answers_question':True,'expectation':'nonempty'})
    from fibo_hybridqa.test_bindings_v6 import rebind_tests
    tests,fixture_rebindings=rebind_tests(tests,library,base_graph,graph)
    s.save(folder/'test_fixture_rebindings.json',fixture_rebindings)
    records=execute_tests(client,q['question'],schema,graph,library,tests,cache)
    available,catalog_report=select_catalog(previous,proposal,library,records,schema,material)
    available,records,auto_decomposition=decompose_admitted(
        available,records,schema,graph,material,client,q['question'],cache,keep_original=True)
    catalog_report['auto_decomposition']=auto_decomposition
    s.save(folder/'function_candidates.json',library)
    s.save(folder/'catalog_validation.json',catalog_report)
    s.save(folder/'auto_decomposition.json',auto_decomposition)
    s.save(folder/'function_patch.json',proposal);s.save(folder/'functions.json',available)
    s.save(folder/'function_tests.json',{'tests':records,'available_function_ids':[f['id'] for f in available]})
    trace=run_agent(client,ps['agent'],q['question'],schema,graph,cache,functions=available)
    s.save(folder/'agent_trace.json',trace)
    evidence_review=candidate_audit(q['question'],source,graph,available,trace,folder,evidence_config)
    metrics=score(trace,gold,metric);s.save(folder/'evaluation.json',metrics)
    return {'graph':graph,'functions':available,'function_candidates':library,'catalog_validation':catalog_report,
            'tests':records,'trace':trace,'metrics':metrics,'schema':schema,'source_units':units,'candidate_evidence':evidence_review}



def failed_evaluation(folder,schema,functions,gold,metric,error,phase):
    graph={'entities':[],'object_facts':[],'data_facts':[],'issues':[str(error)],'quarantined':[],
           'binding_issues':[],'graph_quality':{'passed':False,'critical_count':1,
           'issues':[{'code':'evaluation_validation_failure','severity':'critical',
                      'message':str(error)[:800]}]}}
    trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':phase,'error':str(error)[:2400]}
    tests=[{'function_id':phase,'arguments':None,'answers_question':True,'status':'failed','error':str(error)[:2400],'function_trace':[]}]
    metrics=score(trace,gold,metric)
    s.save(folder/'graph.json',graph);s.save(folder/'agent_trace.json',trace);s.save(folder/'evaluation.json',metrics)
    s.save(folder/'stage_error.json',{'phase':phase,'error_type':type(error).__name__,'detail':str(error)[:2400]})
    return {'graph':graph,'functions':functions,'tests':tests,'trace':trace,'metrics':metrics,'schema':schema,'source_units':{}}


def evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,**kwargs):
    try:return _evaluate(client,ps,folder,q,source,schema,previous,material,gold,metric,cache,**kwargs)
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
        return failed_evaluation(folder,schema,previous,gold,metric,exc,'build_or_evaluation_validation_failed')


def stage_probes(question_id, record):
    # Preserve the actual graph that each admitted version was tested on.
    result = []
    for fn, test in accepted_execution_tests(record['functions'], record['tests']):
        arguments = (test.get('parameter_extraction') or {}).get('arguments', test.get('arguments'))
        result.append({'question_id':question_id, 'function_id':fn['id'], 'definition_sha256':s.digest(fn),
                       'arguments':arguments, 'value':test['result']['value'], 'graph':record['graph']})
    return result


def committed_probes(receipts, functions):
    versions = {f['id']: s.digest(f) for f in functions}
    unique = {}
    for probe in receipts:
        if versions.get(probe['function_id']) == probe['definition_sha256']:
            unique[s.digest(probe)] = probe
    return list(unique.values())


def replay_probes(schema,functions,probes):
    """Deterministic function programs on previously verified, source-local fixtures."""
    lookup={f['id']:f for f in functions};failures=[]
    last_key, prepared = None, None
    for probe in probes:
        try:
            if probe['function_id'] not in lookup:
                raise ValueError('Previously probed function missing')
            key = s.digest(probe['graph'])
            if key != last_key:
                prepared = enrich(schema, probe['graph'])
                last_key = key
            output=run_function(lookup[probe['function_id']],probe['arguments'],schema,prepared,prepared=True)
            # Historical values can be wrong. Protect evidence availability, not the old answer.
            if useful(probe.get('value')) and (not useful(output['value']) or not output.get('fact_ids')):
                raise ValueError('Previously supported probe became empty or lost provenance')
        except (ValueError,KeyError,TypeError,ArithmeticError,IndexError,SyntaxError) as exc:
            failures.append({'question_id':probe['question_id'],'function_id':probe['function_id'],'error':str(exc)[:800]})
    return failures


from decimal import Decimal


def schema_logic(schema,folder):
    folder.mkdir(parents=True,exist_ok=True)
    export_schema(schema,folder/'schema.owl')
    report=reason(folder/'schema.owl');s.save(folder/'logical_validation.json',report)
    return report['status']=='passed'


def record_repair_rejection(folder,error):
    s.save(folder/'repair_error.json',{'type':type(error).__name__,'detail':str(error)[:2000],
        'status':'repair_proposal_rejected','phase':'proposal_validation',
        'request_key':error.request_key,'response_cache_path':error.cache_path,
        'candidate_adopted':False,'recovery':'retain adopted kernel; stop unchanged task repair attempts; continue next question',
        'review_passed':False})


def train(output,indices,allow_engineering_update=False,round_observer=None,initial_state=None,max_joint_repairs=1,evidence_config=None,
          *, observe_impact=True,requirements_batch_size=0):
    sources,questions,gold,metric=load_inputs();ps=prompts()
    output.mkdir(parents=True,exist_ok=True)
    manifest={'version':'hybridqa-robust-v6','indices':indices,'independent_requirements_module':True,'task_description':TASK_DESCRIPTION,'function_portability_guard':True,'function_admission':'joint_contract_v1','task_scoring_stage':'after_agent','helpers_in_catalog':True,'tbox_only':True,'data_cube_enabled':False,
        'exposed_agent_actions':['call_function','finish','abstain'],
        'initial_schema':'verified_checkpoint' if initial_state else 'empty',
        'initial_functions':'verified_checkpoint' if initial_state else 'empty',
        'initial_state_sha256':s.digest(initial_state) if initial_state else None,
        'agent_inputs':['question','schema','function_specs','history'],
        'source_policy':'Draft explicit header+up to 20 rows+column profiles+linked text; Build full current table+linked text without question/gold',
        'prompt_hashes':{n:s.digest(v) for n,v in ps.items()},'max_joint_repairs':max_joint_repairs,
        'implementation':inference_protocol(),'model_roles':model_roles(),
        'selection_manifest_sha256':sha(PREPARED/'selection_manifest.json'),'fibo_enabled':False,
        'round_observer':getattr(round_observer,'version',None),
        'impact_observer':{'version':ImpactObserver.version,
            'modules':{name:sha(ROOT/'src/fibo_hybridqa'/name) for name in
                       ('schema_impact_v6.py','schema_plans_v6.py','graph_bindings_v4.py')}} if observe_impact else None,
        'ontology_evaluation':'oak-step4-training-reference-v3','semantic_audit':'diagnostic_only_not_admission',
        'slot_grounding':'complete_field_vocab_enum_max32_total4096chars; exclusions_and_multi_field_slots_unconstrained',
        'matching_policy':'v6_label_then_single_name_key_then_fuzzy_floor_0.8',
        'candidate_evidence':evidence_config or {'enabled':False},'build_policy':'schema_source_only_v2','judge_reference_policy':'training_gold_diagnostic_only_v1'}
    manifest.update(domain_protocol(indices,requirements_batch_size))
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:
        old_manifest=read(output/'manifest.json')
        # Explicit engineering recovery may revise code and prompt text while
        # preserving the declared task, data, model and repair budget.
        ignored={'implementation','prompt_hashes'}
        old_settings={k:v for k,v in old_manifest.items() if k not in ignored}
        new_settings={k:v for k,v in manifest.items() if k not in ignored}
        if not allow_engineering_update or old_settings!=new_settings or (EXPERIMENT/'test/manifest.json').exists():
            raise ValueError('Changed protocol; choose a fresh output directory')
        s.save(output/'implementation_revisions'/(s.digest(old_manifest)+'.json'),old_manifest)
    s.save(output/'manifest.json',manifest)
    env=role_environment('main');client=ModelClient(env)
    judge_client=ModelClient(role_environment('judge'))
    schema=policy.Schema().model_dump();functions=[];material={};probes=[];results=[];diagnoses=[]
    if initial_state:
        schema=deepcopy(initial_state['schema']);functions=deepcopy(initial_state['functions'])
        material=deepcopy(initial_state['material']);probes=deepcopy(initial_state['probes'])
        diagnoses=deepcopy(initial_state['diagnoses'])
    observer = ImpactObserver(output/'impact_observations', schema) if observe_impact else None
    try:
        contexts={}
        if requirements_batch_size:
            contexts=domain.prepare(client,(PROMPTS/'domain_requirements.md').read_text(encoding='utf-8'),
                output,sources,questions,manifest['domain_requirements']['batches'])
            ps['repair']+=domain.GUIDANCE+domain.REPAIR
        for n in indices:
            q=questions[n-1];source=sources[q['context_id']];material.update(s.source_material(source))
            guidance={'domain_spec':contexts[n]['domain_spec']} if contexts else {}
            folder=output/'questions'/f'{n:03d}';checkpoint=folder/'result.json'
            if round_observer:round_observer.before(n)
            if checkpoint.exists():
                result=read(checkpoint)
                if contexts:
                    domain.verify_checkpoint(folder,result,contexts[n])
                if result['previous_schema_sha256']!=s.digest(schema) or result['previous_functions_sha256']!=s.digest(functions):raise ValueError('Broken checkpoint chain')
                if result['question_id'] != q['id'] or result['context_id'] != source['context_id']:
                    raise ValueError('Checkpoint belongs to a different question or context')
                schema=read(folder/'schema_adopted.json');functions=read(folder/'functions_adopted.json')
                if result['adopted_schema_sha256']!=s.digest(schema) or result['adopted_functions_sha256']!=s.digest(functions):
                    raise ValueError('Committed kernel changed after checkpoint')
                saved_probes = read(folder/'new_probes.json')
                if s.digest(saved_probes) != result['new_probes_sha256']:
                    raise ValueError('Checkpoint probes changed')
                probes.extend(saved_probes);diagnoses.append(read(folder/'diagnosis_final.json'));results.append(result)
                if round_observer:round_observer.after(n)
                if observer:observer.observe(folder,n,source)
                continue
            print('TRAIN '+str(n),flush=True)
            previous_schema,previous_functions=deepcopy(schema),deepcopy(functions)
            s.save(folder/'input.json',{'question':q,'sampled_source':sampled_source(source)})
            try:
                requirements,key=analyze(client,ps['requirements'],TASK_DESCRIPTION,q['question'],source,output/'cache',**guidance)
            except (ValueError,KeyError,TypeError) as exc:
                s.save(folder/'requirements_error.json',{'error_type':type(exc).__name__,'detail':str(exc)[:2400]})
                raise
            s.save(folder/'requirements.json',{'question_id':q['id'],'context_id':source['context_id'],'request_key':key,'requirements':requirements})
            repair_contract=(domain.bound_contract(RequirementRepair,requirements,'requirement_coverage')
                             if contexts else RequirementRepair)
            coverage=[]
            draft_error=None
            try:
                draft,key=draft_schema(client,ps['draft'],q['question'],source,requirements,schema,
                    partition(diagnoses[-1])['schema'] if diagnoses else None,material,output/'cache',guidance)
                coverage=draft['coverage']
                s.save(folder/'schema_draft_patch.json',draft)
                s.save(folder/'schema_normalization.json',policy.normalization_notes(draft['schema_patch']))
                current=policy.patch_schema(schema,draft['schema_patch'],material,sampled_source(source))
            except ValueError as exc:
                draft_error={'error_type':'SCHEMA_CONTRACT','detail':str(exc)}
                current=deepcopy(schema);s.save(folder/'draft_error.json',draft_error)
            requirement_coverage=coverage_report(requirements,current,coverage) if coverage else {'error':'Draft failed; requirements not mapped','all_required_covered':False,'semantics_verified':False}
            s.save(folder/'requirement_coverage.json',requirement_coverage)
            s.save(folder/'schema_draft.json',current)
            logical_ok=schema_logic(current,folder/'draft')
            if logical_ok:
                initial=evaluate(client,ps,folder/'initial',q,source,current,functions,material,gold[q['id']],metric,output/'cache',
                    requirements=requirements,coverage=coverage,
                    feedback=partition(diagnoses[-1])['functions'] if diagnoses else None,evidence_config=evidence_config)
            else:
                initial=failed_evaluation(folder/'initial',current,functions,gold[q['id']],metric,ValueError('Draft OWL logic not passed'),'schema_logic_failed')
            diagnosis=review_ontology(judge_client,ps['judge'],source,q['question'],gold[q['id']],current,
                initial,requirements,requirement_coverage,material,output/'cache'/'judge',folder/'initial_review')
            s.save(folder/'diagnosis_model.json',model_roles()['judge']);s.save(folder/'diagnosis.json',diagnosis)
            s.save(folder/'repair_routes.json',routes(diagnosis))
            final=initial; candidate=None; round_probes=[]
            probe_errors = replay_probes(current, initial['functions'], probes) if logical_ok else []
            gate = transition(previous_schema, previous_functions, initial, probe_errors, logical_ok)
            s.save(folder/'draft_gate.json', gate)
            if gate['schema_status'] == 'adopted':
                adopted_schema, adopted_functions = current, initial['functions']
                round_probes.extend(stage_probes(q['id'], initial))
            else:
                adopted_schema, adopted_functions = previous_schema, previous_functions
            s.save(folder/'retained_catalog_validation.json', {
                'incompatible': initial.get('catalog_validation', {}).get('incompatible_retained_functions', []),
                'acceptance_basis': gate['acceptance_basis'], 'blockers': gate['blockers']})
            repairable=[i for i in diagnosis['issues'] if i['blocking'] and i['category']!='executor']
            repair_failed=False
            repair_protocol_failed=False
            if repairable:
                try:
                    def validate(v):
                        if contexts:
                            domain.guard_evidence(current,v['schema_patch'],source)
                        sc=policy.patch_schema(current,v['schema_patch'],material,sampled_source(source))
                        guard_schema(adopted_schema, sc)
                        validate_portability(check_function_proposal(initial['functions'],v['function_patch'],sc,material),initial['graph'])
                        report=coverage_report(requirements,sc,v['requirement_coverage'])
                        require_valid_references(report)
                        return v
                    patch,key=s.invoke(client,ps['repair'],{**guidance,'question':q['question'],'source':source,
                        'function_candidates':initial.get('function_candidates',initial['functions']),
                        'catalog_validation':initial.get('catalog_validation',{}),
                        'requirements':requirements,'requirement_coverage':requirement_coverage,
                        'schema':current,'graph':initial['graph'],'functions':initial['functions'],
                        'function_tests':initial['tests'],'agent_trace':initial['trace'],'diagnosis':diagnosis,
                        'candidate_evidence':initial.get('candidate_evidence'),
                        'kernel_blockers':gate['blockers'],
                        'partitioned_suggestions':partition(diagnosis),
                        'evaluation':initial['metrics'],'operator_contracts':catalog(include_bindings=True),
                        'grounding_context':compose_grounding_context(current,coverage)},repair_contract,validate,output/'cache')
                    candidate_schema=policy.patch_schema(current,patch['schema_patch'],material,sampled_source(source))
                    s.save(folder/'schema_normalization_candidate.json',policy.normalization_notes(patch['schema_patch']));s.save(folder/'repair_patch.json',patch);s.save(folder/'schema_candidate.json',candidate_schema)
                    logical=schema_logic(candidate_schema,folder/'candidate')
                    if logical:
                        candidate=evaluate(client,ps,folder/'candidate',q,source,candidate_schema,initial['functions'],material,
                            gold[q['id']],metric,output/'cache',fixed_proposal=patch['function_patch'],requirements=requirements,
                            coverage=patch['requirement_coverage'],base_graph=initial['graph'],evidence_config=evidence_config)
                        regressions=replay_probes(candidate_schema,candidate['functions'],probes+round_probes)
                        gate=transition(adopted_schema, adopted_functions, candidate, regressions, logical)
                        s.save(folder/'repair_gate.json',gate)
                        if gate['schema_status']=='adopted':
                            adopted_schema, adopted_functions = candidate_schema, candidate['functions']
                            coverage=patch['requirement_coverage']
                            final=candidate
                            round_probes.extend(stage_probes(q['id'], candidate))
                        else:
                            repair_failed=True
                    else:
                        repair_failed=True
                except s.ModelResponseValidationError as exc:
                    repair_failed=True;repair_protocol_failed=True
                    record_repair_rejection(folder,exc)
                except (ValueError,KeyError,TypeError) as exc:
                    repair_failed=True
                    s.save(folder/'repair_error.json',{'type':type(exc).__name__,'detail':str(exc)[:2000]})
            # Re-evaluate only the committed S/F pair after rollback.
            if s.digest(final['schema'])!=s.digest(adopted_schema) or s.digest(final['functions'])!=s.digest(adopted_functions):
                # Report the adopted kernel, not an unadopted candidate's answer.
                coverage=[]
                requirement_coverage={'checks':[], 'all_required_covered':False, 'semantics_verified':False,
                                      'reason':'candidate_rolled_back'}
                adopted_folder=folder/'adopted_evaluation'
                if not adopted_schema['classes']:
                    final=failed_evaluation(adopted_folder,adopted_schema,adopted_functions,gold[q['id']],
                                            metric,ValueError('No committed kernel yet'),'candidate_rolled_back')
                else:
                    try:
                        actual_graph,key,units=build_graph(client,ps['build'],source,adopted_schema,output/'cache')
                        apply_graph_quality(adopted_folder,adopted_schema,actual_graph,coverage)
                        actual_trace=run_agent(client,ps['agent'],q['question'],adopted_schema,actual_graph,output/'cache',functions=adopted_functions)
                        s.save(folder/'adopted_reanswer.json',actual_trace)
                        final={'schema':adopted_schema,'functions':adopted_functions,'tests':[],
                               'graph':actual_graph,'trace':actual_trace,'source_units':units,
                               'candidate_evidence':candidate_audit(q['question'],source,actual_graph,adopted_functions,actual_trace,adopted_folder,evidence_config),
                               'metrics':score(actual_trace,gold[q['id']],metric)}
                    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
                        final=failed_evaluation(adopted_folder,adopted_schema,adopted_functions,gold[q['id']],
                                                metric,exc,'rollback_evaluation_failed')
            final_coverage=coverage_report(requirements,adopted_schema,coverage) if coverage else requirement_coverage
            final_diagnosis=(review_ontology(judge_client,ps['judge'],source,q['question'],gold[q['id']],adopted_schema,
                final,requirements,final_coverage,material,output/'cache'/'judge',folder/'final_review')
                if candidate is not None or final is not initial else diagnosis)
            repairs_used=int(bool(repairable))
            final_review_path='final_review' if candidate is not None or final is not initial else 'initial_review'
            # Further rounds use the actual adopted state and keep every attempt immutable.
            for repair_no in range(repairs_used+1,max_joint_repairs+1):
                if repair_protocol_failed:break
                actionable=[i for i in final_diagnosis['issues'] if i['blocking'] and i['category']!='executor']
                if not actionable:break
                repairs_used=repair_no
                attempt_folder=folder/'repairs'/f'{repair_no:03d}'
                base_schema=deepcopy(adopted_schema);base_functions=deepcopy(adopted_functions);base_record=final
                def validate_extra(v):
                    if contexts:
                        domain.guard_evidence(base_schema,v['schema_patch'],source)
                    sc=policy.patch_schema(base_schema,v['schema_patch'],material,sampled_source(source))
                    guard_schema(base_schema, sc)
                    validate_portability(check_function_proposal(base_functions,v['function_patch'],sc,material),base_record['graph'])
                    require_valid_references(coverage_report(requirements,sc,v['requirement_coverage']))
                    return v
                repair_phase='proposal_validation'
                try:
                    patch,key=s.invoke(client,ps['repair'],{**guidance,'question':q['question'],'source':source,
                        'requirements':requirements,'requirement_coverage':final_coverage,
                        'schema':base_schema,'graph':base_record['graph'],'functions':base_functions,
                        'function_candidates':base_record.get('function_candidates',base_functions),
                        'catalog_validation':base_record.get('catalog_validation',{}),
                        'function_tests':base_record['tests'],'agent_trace':base_record['trace'],
                        'diagnosis':final_diagnosis,'kernel_blockers':gate['blockers'],'partitioned_suggestions':partition(final_diagnosis),
                        'candidate_evidence':base_record.get('candidate_evidence'),
                        'evaluation':base_record['metrics'],'operator_contracts':catalog(include_bindings=True),
                        'grounding_context':compose_grounding_context(base_schema,coverage)},
                        repair_contract,validate_extra,output/'cache')
                    repair_phase='candidate_evaluation'
                    s.save(attempt_folder/'repair_patch.json',patch)
                    sc=policy.patch_schema(base_schema,patch['schema_patch'],material,sampled_source(source))
                    s.save(attempt_folder/'schema_candidate.json',sc)
                    if not schema_logic(sc,attempt_folder/'candidate'):
                        repair_failed=True
                        continue
                    proposed=evaluate(client,ps,attempt_folder/'candidate',q,source,sc,base_functions,material,
                        gold[q['id']],metric,output/'cache',fixed_proposal=patch['function_patch'],
                        requirements=requirements,coverage=patch['requirement_coverage'],
                        base_graph=base_record['graph'], evidence_config=evidence_config)
                    regressions=replay_probes(sc,proposed['functions'],probes+round_probes)
                    gate=transition(base_schema,base_functions,proposed,regressions,True)
                    s.save(attempt_folder/'repair_gate.json',gate)
                    if gate['schema_status']=='adopted' and gate['function_status']=='adopted':
                        final=proposed;candidate=proposed;adopted_schema=sc;adopted_functions=proposed['functions']
                        round_probes.extend(stage_probes(q['id'], proposed))
                        coverage=patch['requirement_coverage']
                    final_coverage=coverage_report(requirements,adopted_schema,coverage) if coverage else requirement_coverage
                    repair_phase='review'
                    final_diagnosis=review_ontology(judge_client,ps['judge'],source,q['question'],gold[q['id']],
                        adopted_schema,final,requirements,final_coverage,material,output/'cache'/'judge',attempt_folder/'review')
                    final_review_path=str((attempt_folder/'review').relative_to(folder))
                    repair_failed=bool(gate['blockers'])
                except s.ModelResponseValidationError as exc:
                    if repair_phase!='proposal_validation':raise
                    repair_failed=True
                    record_repair_rejection(attempt_folder,exc)
                    break
                except (ValueError,KeyError,TypeError) as exc:
                    repair_failed=True
                    s.save(attempt_folder/'repair_error.json',{'type':type(exc).__name__,'detail':str(exc)[:2000]})
            # Last round, last repair: ensure the saved graph, tests and probes use the same kernel.
            if final['functions'] != adopted_functions or final['schema'] != adopted_schema:
                raise RuntimeError('Evaluation disagrees with the committed kernel')
            if (gate['schema_sha256'], gate['functions_sha256']) == (s.digest(adopted_schema), s.digest(adopted_functions)):
                diagnostics = gate['execution_regression_diagnostics']
            else:
                diagnostics = replay_probes(adopted_schema,adopted_functions,probes)
            s.save(folder/'execution_regression_diagnostics.json', diagnostics)
            if diagnostics:
                raise RuntimeError('Committed kernel failed prior execution probes; inspect diagnostics')
            diagnoses.append(final_diagnosis)
            review_stop=stop_receipt(final_diagnosis,repairs_used,max_joint_repairs,repair_failed)
            review_stop['final_review_path']=final_review_path
            s.save(folder/'diagnosis_final.json',final_diagnosis)
            s.save(folder/'review_stop.json',review_stop)
            s.save(folder/'repair_suggestion_application.json',suggestion_application(
                diagnosis,current,initial['functions'],adopted_schema,adopted_functions))
            s.save(folder/'next_round_feedback.json',review_stop['next_round_feedback'])
            schema,functions=adopted_schema,adopted_functions
            s.save(folder/'requirement_coverage_adopted.json',coverage_report(requirements,schema,coverage) if coverage else requirement_coverage)
            s.save(folder/'graph_adopted.json',{'context_id':source['context_id'],'schema_sha256':s.digest(schema),**final['graph']})
            export_graph(schema,final['graph'],folder/'graph_adopted.ttl')
            new=committed_probes(round_probes, functions)
            probes.extend(new);s.save(folder/'new_probes.json',new)
            s.save(folder/'schema_adopted.json',schema);s.save(folder/'functions_adopted.json',functions)
            result={'sequence':n,'question_id':q['id'],'context_id':source['context_id'],
                'new_probes_sha256':s.digest(new),
                'adopted_schema_sha256':s.digest(adopted_schema),'adopted_functions_sha256':s.digest(adopted_functions),
                'previous_schema_sha256':s.digest(previous_schema),'previous_functions_sha256':s.digest(previous_functions),
                'initial':initial['metrics'],'final':final['metrics'],'issue_categories':[i['category'] for i in diagnosis['issues']],
                'judge_model':judge_client.env['OPENAI_MODEL'],'draft_logic_passed':logical_ok,
                'runtime_blockers':runtime_blockers([final_diagnosis]),
                'ontology_review_passed':review_stop['review_passed'],'review_stop_reason':review_stop['stop_reason'],
                'unresolved_blocking_issue_ids':review_stop['blocking_issue_ids'],'candidate_preserved':candidate is not None,
                'task_assessment_verdict':final_diagnosis.get('task_assessment',{}).get('verdict'),
                'candidate_evidence_status':(final.get('candidate_evidence') or {}).get('status','disabled'),
                'candidate_evidence_decision':(final.get('candidate_evidence') or {}).get('decision',{}).get('status'),
                'candidate_ranking_status':(final.get('candidate_evidence') or {}).get('ranking',{}).get('status'),
                'committed_functions':len(functions),
                'graph_quality_passed':graph_quality_passed(final['graph']),
                'graph_quality_critical_issues':[
                    issue['code'] for issue in (final['graph'].get('graph_quality') or {}).get('issues',[])
                    if issue.get('severity')=='critical']}
            if contexts:
                receipt=domain.audit(source,schema,final['graph'],requirements,coverage)
                s.save(folder/'competency_audit.json',receipt)
                result.update(domain_packet_sha256=contexts[n]['packet_sha256'],
                              requirements_sha256=s.digest(read(folder/'requirements.json')),
                              competency_audit_sha256=s.digest(receipt))
            results.append(result)
            s.save(output/'schema_final.json',schema);s.save(output/'functions_final.json',functions)
            export_schema(schema,output/'schema_final.owl')
            s.save(output/'probes.json',probes)
            runtime=runtime_blockers(diagnoses);freeze=freeze_readiness(functions,results,runtime)
            summary={'status':'completed' if len(results)==len(indices) else 'running','completed':len(results),'expected':len(indices),
                'em':sum(r['final']['em'] for r in results)/len(results),'f1':sum(r['final']['f1'] for r in results)/len(results),
                'functions':len(functions),'runtime_incidents':runtime,
                'graph_quality_passed':all(r.get('graph_quality_passed',False) for r in results),
                'rounds_with_graph_quality_failures':[
                    r['sequence'] for r in results if not r.get('graph_quality_passed',False)],
                'freeze_ready':freeze['ready'],'freeze_blockers':freeze['blockers'],
                'ontology_review_passed':all(r.get('ontology_review_passed',False) for r in results),
                'rounds_with_unresolved_blocking_faults':[r['sequence'] for r in results if not r.get('ontology_review_passed',False)],'results':results}
            s.save(output/'summary.json',summary)
            s.save(checkpoint,result)
            if round_observer:round_observer.after(n)
            if observer:observer.observe(folder,n,source)
            print('DONE '+str(n)+' EM '+str(initial['metrics']['em'])+' -> '+str(final['metrics']['em'])+' F='+str(len(functions)),flush=True)
    finally:
        client.close();judge_client.close()


def release_metadata(training, status, schema, functions):
    blockers = list(status.get('freeze_blockers', []))
    if status.get('results') and status['results'][-1].get('adopted_schema_sha256'):
        last = status['results'][-1]
        if (s.digest(schema), s.digest(functions)) != (last['adopted_schema_sha256'], last['adopted_functions_sha256']):
            raise ValueError('Training outputs do not match the last committed S/F pair')
        checkpoint = training/'questions'/f"{last['sequence']:03d}"/'result.json'
        if not checkpoint.exists() or read(checkpoint) != last:
            raise ValueError('Final round has no matching commit receipt')
        release = 'ready' if status.get('freeze_ready') and not blockers and status['status']=='completed' else 'diagnostic_only'
    else:
        if read(training/'manifest.json').get('function_admission') == 'joint_contract_v1':
            raise ValueError('Missing joint checkpoint digest')
        release = 'unverified'
    return {'release_status':release, 'freeze_blockers':blockers}


def inspect_frozen_graph(folder, source, schema, graph):
    apply_graph_quality(folder, schema, graph)
    if 'table' in source:
        s.save(folder/'domain_coverage.json', coverage_record(schema, source, graph, None))


def frozen_run(training,output,split):
    summary=read(training/'summary.json')
    if summary['status']!='completed' or not summary['freeze_ready']:
        raise ValueError('Training incomplete or freeze blockers remain: '+repr(summary.get('freeze_blockers')))
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    output.mkdir(parents=True,exist_ok=True);ps=prompts();sources,questions,gold,metric=load_inputs(split)
    manifest={**release_metadata(training, summary, schema, functions),
        'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),
        'agent_actions':['call_function','finish','abstain'],'agent_inputs':['question','schema','function_specs','history'],'test_time_updates':False,'fibo_enabled':False,
        'scope':'final-schema training replay' if split=='train' else 'previously evaluated dev15; diagnostic comparison only',
        'split':split,'selection_manifest_sha256':sha(PREPARED/'selection_manifest.json'),
        'model_roles':model_roles(),**inference_protocol()}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Frozen protocol changed; do not mix output versions')
    s.save(output/'manifest.json',manifest);s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    env=role_environment('main')
    if env.get('GRAPH_EXPERIENCE_MODE')!='off':env['GRAPH_EXPERIENCE_MODE']='read_only'
    client=ModelClient(env);results=[]
    try:
        for n,q in enumerate(questions,1):
            folder=output/'questions'/f'{n:03d}'
            if (folder/'result.json').exists():results.append(read(folder/'result.json'));continue
            print(('REPLAY' if split=='train' else 'TEST')+' '+str(n),flush=True)
            try:
                graph,key,units=build_graph(client,ps['build'],sources[q['context_id']],schema,output/'cache')
                inspect_frozen_graph(folder, sources[q['context_id']], schema, graph)
                s.save(folder/'source_units.json',units)
                trace=run_agent(client,ps['agent'],q['question'],schema,graph,output/'cache',functions=functions)
            except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
                graph={'entities':[],'object_facts':[],'data_facts':[],'issues':[str(exc)[:2400]],
                       'quarantined':[],'binding_issues':[],
                       'graph_quality':{'passed':False,'critical_count':1,
                       'issues':[{'code':'frozen_validation_failure','severity':'critical',
                                  'message':str(exc)[:800]}]}}
                trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':'frozen_validation_failure','error':str(exc)[:2400]}
            s.save(folder/'graph.json',{'context_id':q['context_id'],'schema_sha256':s.digest(schema),**graph})
            export_graph(schema,graph,folder/'graph.ttl');s.save(folder/'agent_trace.json',trace)
            result={'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
                'metrics':score(trace,gold[q['id']],metric),
                'graph_quality_passed':graph_quality_passed(graph)}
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
    parser=argparse.ArgumentParser();parser.add_argument('--stage',choices=['train','replay','infer','functions'],default='train')
    parser.add_argument('--output',type=Path,default=None)
    parser.add_argument('--training',type=Path,default=EXPERIMENT/'train')
    parser.add_argument('--replayed',type=Path,default=EXPERIMENT/'train_replay')
    parser.add_argument('--indices',type=int,nargs='+',default=list(range(1,36)),help='Training sequence IDs (1-35); subset runs are pilots, not the full benchmark')
    parser.add_argument('--requirements-batch-size',type=int,choices=range(8),default=0,
                        help='Deprecated alias for batch size, or shared R size in legacy sequential mode.')
    parser.add_argument('--batch-size',type=int,default=7)
    parser.add_argument('--repair-budget',type=int,default=1)
    parser.add_argument('--function-library',type=Path,help='Saved functions.json or candidate checkpoint; definitions are revalidated and executed before reuse.')
    parser.add_argument('--legacy-sequential',action='store_true',help='Reproduce the historical per-question workflow.')
    parser.add_argument('--resume-engineering-fix',action='store_true');args=parser.parse_args()
    if len(set(args.indices))!=len(args.indices) or any(i<1 or i>35 for i in args.indices):parser.error('indices must be unique training IDs in 1-35')
    if args.stage!='train' and args.requirements_batch_size:parser.error('Domain specification is training only')
    if args.function_library and (args.stage not in ('train','functions') or args.legacy_sequential):
        parser.error('Function library continuation supports batch train/functions only')
    if args.stage=='functions':
        import run_batch_hybridqa_v6 as batch
        batch.run_functions(args.training,args.output or EXPERIMENT/'function_continuation',args.indices,args.function_library)
    elif args.stage=='train':
        if args.legacy_sequential:
            train(args.output or EXPERIMENT/'train',args.indices,args.resume_engineering_fix,
                  requirements_batch_size=args.requirements_batch_size)
        else:
            import run_batch_hybridqa_v6 as batch
            batch.train(args.output or EXPERIMENT/'batch_train',args.indices,
                        args.requirements_batch_size or args.batch_size,args.repair_budget,
                        initial_function_library=args.function_library)
    elif read(args.training/'summary.json').get('mode')=='batch_v6':
        import run_batch_hybridqa_v6 as batch
        batch.frozen(args.training,args.output or EXPERIMENT/('batch_replay' if args.stage=='replay' else 'batch_test'),
                     'train' if args.stage=='replay' else 'test')
    elif args.stage=='replay':frozen_run(args.training,args.output or EXPERIMENT/'train_replay','train')
    else:infer(args.training,args.replayed,args.output or EXPERIMENT/'test')
