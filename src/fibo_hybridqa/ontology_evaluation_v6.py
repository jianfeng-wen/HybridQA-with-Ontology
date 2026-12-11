"""Post-Eval OaK-style review, structured repair partitioning and stop receipts."""
import re
from typing import Literal
from pydantic import Field
from . import sequential_schema_v4 as s
from .judge_v4 import Diagnosis, validate_diagnosis, execution_index
from .graph_bindings_v4 import binding_issues
from .matching_policy_v6 import catalog
from .function_semantic_audit_v6 import audit, graph_value_observations
from .grounding_patterns_v6 import summarize_grounding


class Suggestion(s.Strict):
    target_kind: Literal['entity_type', 'relation_type', 'function']
    target_id: str = Field(min_length=1)
    action: Literal['add', 'delete', 'modify']
    delta: dict
    reason: str = Field(min_length=1)
    issue_ids: list[str] = Field(min_length=1)
    validation_notes: list[str] = Field(default_factory=list)


class TaskAssessment(s.Strict):
    verdict: Literal['supported', 'unsupported', 'ambiguous']
    reason: str = Field(min_length=1)
    reference_alignment: str = Field(min_length=1)
    schema_expressivity: str = 'not_assessed'
    build_fidelity: str = 'not_assessed'
    function_constraint_use: str = 'not_assessed'


class OntologyDiagnosis(Diagnosis):
    task_assessment: TaskAssessment
    suggestions: list[Suggestion] = Field(default_factory=list)


def partition(diagnosis):
    values = diagnosis.get('suggestions', [])
    entities = [v for v in values if v['target_kind'] == 'entity_type']
    relations = [v for v in values if v['target_kind'] == 'relation_type']
    functions = [v for v in values if v['target_kind'] == 'function']
    return {'entity_types': entities, 'relation_types': relations, 'functions': functions,
            'schema': entities + relations,
            'operational_issues': [v for v in diagnosis['issues'] if v['category'] in ('graph', 'slots', 'executor', 'answer_output')]}


def repair_targets(schema, functions, candidates):
    """State allowed actions explicitly; candidate definitions are not live tools."""
    rows = [{'target_kind': kind, 'target_id': item['id'], 'status': 'existing_kernel',
             'allowed_actions': ['modify', 'delete']}
            for kind, items in [('entity_type', schema['classes']),
                                ('relation_type', schema['object_properties'] + schema['data_properties']),
                                ('function', functions)] for item in items]
    live = {fn['id'] for fn in functions}
    rows += [{'target_kind': 'function', 'target_id': fn['id'], 'status': 'pending_candidate_not_in_F',
              'allowed_actions': ['add']} for fn in candidates if fn['id'] not in live]
    return rows


def validate_review(value, material, execution, schema, functions, candidates=(), obligations=(),
                    evidence_normalizations=None, evidence_rejections=None):
    value = OntologyDiagnosis.model_validate(value).model_dump()
    for issue in value['issues']:
        unknown=set(issue['execution_refs'])-execution.keys()
        if unknown:
            from difflib import get_close_matches
            nearby={key:get_close_matches(key,execution.keys(),n=3,cutoff=.3) for key in sorted(unknown)}
            raise ValueError('Issue '+issue['id']+': unknown execution_refs '+str(nearby)+
                             '. Use exact listed keys or valid JSON Pointers into the supplied artifacts.')
        kept_evidence=[]
        for evidence in issue['evidence']:
            source_id, quote = evidence['source_id'], evidence['quote']
            original=material.get(source_id)
            if original is None:
                matches=[candidate for candidate,text in material.items() if quote in text]
                if len(matches)==1:
                    evidence['source_id']=matches[0]
                    if evidence_normalizations is not None:
                        evidence_normalizations.append({'issue_id':issue['id'],'requested_source_id':source_id,
                            'effective_source_id':matches[0],'quote':quote,'kernel_changed':False})
                    source_id=matches[0];original=material[source_id]
                elif len(matches)>1:
                    if evidence_rejections is None:
                        raise ValueError('Issue '+issue['id']+': source_id='+source_id+
                            ' is absent and the exact quote matches multiple sources: '+repr(matches)+
                            '. Choose the correct original source_id.')
                    if evidence_rejections is not None:
                        evidence_rejections.append({'issue_id':issue['id'],'source_id':source_id,'quote':quote,
                            'reason':'ambiguous_exact_quote','matching_source_ids':matches})
                    continue
            if source_id not in material:
                if evidence_rejections is None:
                    destination = ('Use execution_refs=["'+source_id+'"] and remove this item from evidence.'
                                   if source_id in execution else
                                   'Use an exact key from review_contract.original_source_ids for evidence, '
                                   'or a key from execution_index in execution_refs.')
                    raise ValueError('Issue '+issue['id']+': source_id='+source_id+
                                     ' is not an original source ID. '+destination+
                                     ' Do not quote serialized graph records as original text.')
                if evidence_rejections is not None:
                    evidence_rejections.append({'issue_id':issue['id'],'source_id':source_id,'quote':quote,
                        'reason':'unknown_source_id','matching_source_ids':[]})
                continue
            if not quote.strip() or quote not in material[source_id]:
                if evidence_rejections is None:
                    raise ValueError('Issue '+issue['id']+': quote is not a verbatim substring of source_id='
                                     +source_id+'. Copy the original wording exactly, without adding labels, '
                                     'normalizing dates or inventing punctuation. For graph/execution values use execution_refs.')
                if evidence_rejections is not None:
                    evidence_rejections.append({'issue_id':issue['id'],'source_id':source_id,'quote':quote,
                        'reason':'non_verbatim_quote','matching_source_ids':[]})
                continue
            kept_evidence.append(evidence)
        issue['evidence']=kept_evidence
    validate_diagnosis(value, material, execution)
    for obligation in obligations:
        if not obligation['blocks_answer_path']:continue
        refs={'graph:data_facts:'+f for f in obligation['fact_ids']}
        if not any(i['blocking'] and i['category'] in ('schema','graph') and any(ref in refs or (isinstance(execution.get(ref),dict) and execution[ref].get('id') in obligation['fact_ids']) for ref in i['execution_refs']) for i in value['issues']):
            raise ValueError('Blocking RELATION_QUALIFIER_COLLISION for '+obligation['property_id']+
                ': participant/time attribution is missing. Diagnose a blocking schema/graph issue and cite '+str(sorted(refs))+
                '. Projection/flattening cannot recover which time belongs to which participant; use an event/association model.')
    targets = {'entity_type': {v['id'] for v in schema['classes']},
               'relation_type': {v['id'] for k in ('object_properties', 'data_properties') for v in schema[k]},
               'function': {v['id'] for v in functions}}
    issue_ids = {v['id'] for v in value['issues']}
    if (value['task_assessment']['verdict'] == 'unsupported'
            and not any(v['blocking'] for v in value['issues'])):
        raise ValueError('An unsupported task path must identify a blocking fault')
    for suggestion in value['suggestions']:
        from .function_models_v4 import FunctionStep
        allowed_operators = set(FunctionStep.model_fields['operator'].annotation.__args__)
        unsupported=set()
        def check_operators(node):
            if isinstance(node, dict):
                if 'operator' in node and node['operator'] not in allowed_operators:
                    unsupported.add(str(node['operator']))
                for child in node.values():check_operators(child)
            elif isinstance(node, list):
                for child in node:check_operators(child)
        if suggestion['target_kind']=='function':check_operators(suggestion['delta'])
        suggestion['validation_notes']=['NOT_EXECUTABLE: unsupported proposed operator '+op+'; Repair must compile this proposal using declared operators before admission.' for op in sorted(unsupported)]

        if not set(suggestion['issue_ids']) <= issue_ids:
            raise ValueError('Repair suggestion cites unknown issue IDs')
        exists = suggestion['target_id'] in targets[suggestion['target_kind']]
        if suggestion['action'] in ('modify', 'delete') and not exists:
            pending = suggestion['target_kind'] == 'function' and any(
                fn['id'] == suggestion['target_id'] for fn in candidates)
            raise ValueError('Modify/delete must target an existing kernel artifact. Invalid target_kind='
                             + suggestion['target_kind'] + ', target_id=' + suggestion['target_id']
                             + ', status=' + ('pending_candidate_not_in_F' if pending else 'absent')
                             + ', requested_action=' + suggestion['action']
                             + '. Use action=add with a concrete corrected definition to propose this artifact; '
                             'do not mark a candidate as already validated.')
        if suggestion['action'] == 'add' and exists:
            suggestion['action']='modify'
            suggestion['validation_notes'].append('ACTION_NORMALIZED: requested add for existing '+suggestion['target_kind']+' '+suggestion['target_id']+'; effective suggestion action is modify. This normalizes a declarative repair intent only; no kernel artifact has been changed. Repair must still produce and validate a complete patch.')
        if suggestion['action'] != 'delete' and not suggestion['delta']:
            raise ValueError('Add/modify suggestions require a concrete definition delta')
    missing_links=[]
    for issue in value['issues']:
        if issue['blocking'] and issue['category'] in ('schema', 'function', 'function_coverage'):
            allowed = {'entity_type', 'relation_type'} if issue['category'] == 'schema' else {'function'}
            linked=[v for v in value['suggestions']
                    if issue['id'] in v['issue_ids'] and v['target_kind'] in allowed]
            if linked:continue
            explicit=[v for v in value['suggestions'] if issue['id'] in v['issue_ids']]
            if len(explicit)==1:
                candidate=explicit[0]
                candidate['validation_notes'].append(
                    'ISSUE_TARGET_KIND_REVIEW: issue '+issue['id']+' is categorized as '
                    +issue['category']+' but its only explicit repair suggestion targets '
                    +candidate['target_kind']+' '+candidate['target_id']+'. Repair must verify '
                    'whether the diagnosis category or target should be treated as a graph/schema '
                    'build issue before changing the kernel.')
                continue
            candidates=[v for v in value['suggestions'] if v['target_kind'] in allowed
                        and (not issue.get('target_id') or v['target_id']==issue['target_id'])]
            if len(candidates)==1:
                candidate=candidates[0]
                candidate['issue_ids'].append(issue['id'])
                candidate['validation_notes'].append(
                    'ISSUE_LINK_NORMALIZED: the single '+issue['category']+' repair suggestion for '
                    +candidate['target_id']+' was also the unambiguous repair route for issue '
                    +issue['id']+'. Definitions and kernel artifacts are unchanged.')
                continue
            missing_links.append(issue['id'])
    if missing_links:
        raise ValueError('Blocking schema/function issues require a structured repair suggestion of the correct target kind; unresolved issue_ids='
                         +repr(sorted(missing_links))+'. Return one explicit target or make one correct-kind suggestion unambiguous.')
    return value


def apply_evidence_obligations(diagnosis, evidence_review):
    """Keep model judgment distinct from deterministic pending-review obligations."""
    from copy import deepcopy
    effective=deepcopy(diagnosis)
    if not evidence_review:return effective, []
    reasons=[]
    if evidence_review.get('pending_source_identity_review'):
        reasons.append(('pending_source_identity', 'Multiple answer candidates involve identical linked prose under different anchor names. Source identity has not been verified. This is a pending review, not proof that a fact is false.', 'graph'))
    if diagnosis.get('task_assessment',{}).get('verdict')=='ambiguous' and not any(i['blocking'] for i in diagnosis['issues']):
        reasons.append(('unresolved_task_ambiguity', 'The model task assessment remains ambiguous; this cannot be reported as a clean task review.', 'answer_output'))
    added=[]
    for code, observation, category in reasons:
        issue={'id':'runtime_evidence_'+code, 'category':category, 'target_id':None,
            'observation':observation, 'execution_refs':['candidate_evidence'], 'evidence':[],
            'root_cause_hypothesis':'Verification of source identity or full task constraints remains incomplete; no candidate is automatically rejected.',
            'repair_action':'Inspect the original source clauses and participant identities. Preserve supported alternatives; do not use rank one, invented singleton constraints, or gold to force a choice.',
            'acceptance':[{'kind':'source_evidence','description':'Resolve the source identity/task constraint with exact source support, or preserve the unresolved state at the repair budget.'}],
            'blocking':True}
        # Reserve deterministic IDs; retain any model issue without overwriting it.
        used={i['id'] for i in effective['issues']}
        while issue['id'] in used:issue['id']+='_runtime'
        effective['issues'].append(issue);added.append(issue)
    return effective, added


def review(client, prompt, source, question, reference, schema, record, requirements,
           coverage, material, cache, folder):
    semantic_audit = audit(record.get('function_candidates', record['functions']), record['tests'])
    grounding_summary=summarize_grounding(semantic_audit)
    from .relation_scope_v6 import qualifier_collisions
    obligations=qualifier_collisions(schema,record['graph'],record.get('function_candidates',record['functions']))
    value_audit = graph_value_observations(record['graph'])
    value_audit += obligations
    execution = execution_index(record, schema)
    execution['build_quality'] = record['graph'].get('construction_quality',{})
    execution['training_reference'] = reference
    execution['question'] = {'text': question, 'kind': 'query_not_source_corpus'}
    for kind in ('entities', 'object_facts', 'data_facts'):
        for item in record['graph'][kind]:
            execution['graph:'+kind+':'+item['id']] = item
    execution.update(graph_issues={'issues': record['graph'].get('issues', []),
                                  'build_feedback': record['graph'].get('build_feedback', []),
                                  'quarantined': record['graph'].get('quarantined', [])},
                     agent_trace=record['trace'], binding_issues=binding_issues(schema, record['graph']),
                     constraint_issues=record['graph'].get('constraint_issues', []),
                     function_tests=record['tests'], catalog_validation=record.get('catalog_validation', {}),
                     function_semantic_audit=semantic_audit, function_grounding_summary=grounding_summary,
                     graph_value_observations=value_audit)
    for group, elements in schema.items():
        for element in elements:
            execution['schema:' + element['id']] = {'group': group, **element}
    for fn in record.get('function_candidates', record['functions']):
        execution['function:' + fn['id']] = fn
    for row in semantic_audit:
        execution['semantic_audit:' + row['function_id']] = row
    if record.get('candidate_evidence'):
        execution['candidate_evidence'] = record['candidate_evidence']
        for index, item in enumerate(record['candidate_evidence'].get('candidates', [])):
            execution['candidate:'+str(index)] = item
    from .review_packet_v6 import packet
    payload = packet(schema, record['graph'], record['functions'], record, question, semantic_audit,
                     value_audit, material, catalog(), repair_targets(schema, record['functions'], record.get('function_candidates', [])),reference=reference)
    s.save(folder / 'function_semantic_audit.json', semantic_audit)
    s.save(folder / 'function_grounding_summary.json', grounding_summary)
    s.save(folder / 'graph_value_observations.json', value_audit)
    reference_normalizations=[]
    evidence_normalizations=[]
    evidence_rejections=[]
    def normalize_reference(ref):
        if ref=='/schema/functions':return '/functions'
        if ref=='/evaluation/reference_answer':return '/training_reference'
        match=re.fullmatch(r'/graph/(entities|object_facts|data_facts)/([A-Za-z][A-Za-z0-9_]*)',ref)
        if match:
            exact='graph:'+match.group(1)+':'+match.group(2)
            if exact in execution:return exact
        match=re.fullmatch(r'/trajectory/agent_trace/events/(\d+)/observation/result(/.*)?',ref)
        if match:
            return ('/trajectory/agent_trace/events/'+match.group(1)
                    +'/observation'+(match.group(2) or ''))
        match=re.fullmatch(r'/trajectory/agent_trace/events/(\d+)/observation/function_trace(/.*)?',ref)
        if match:
            return ('/trajectory/agent_trace/events/'+match.group(1)
                    +'/observation/trace'+(match.group(2) or ''))
        match=re.fullmatch(r'/trajectory/agent_trace/events/(\d+)/observation/parameter_extraction/(slots|resolutions|request_keys|categorical_candidates|normalizations)(/.*)?',ref)
        if match:
            return ('/trajectory/agent_trace/events/'+match.group(1)
                    +'/observation/parameter_extraction/query_extraction/'+match.group(2)
                    +(match.group(3) or ''))
        return ref
    def validate_packet(value):
        indexed=dict(execution)
        def unique_event_pointer(ref):
            match=re.fullmatch(r'/trajectory/agent_trace/events/\d+(/.*)',ref)
            if not match:return ref
            from jsonpointer import resolve_pointer,JsonPointerException
            candidates=[]
            for index in range(len(payload['trajectory']['agent_trace']['events'])):
                candidate='/trajectory/agent_trace/events/'+str(index)+match.group(1)
                try:resolve_pointer(payload,candidate)
                except (JsonPointerException,KeyError,IndexError,TypeError,ValueError):continue
                candidates.append(candidate)
            return candidates[0] if len(candidates)==1 else ref
        for issue in value['issues']:
            normalized=[]
            for ref in issue['execution_refs']:
                mapped=normalize_reference(ref)
                mapped=unique_event_pointer(mapped)
                if mapped!=ref:
                    reference_normalizations.append({'issue_id':issue['id'],'requested_ref':ref,
                        'effective_ref':mapped,'kernel_changed':False})
                normalized.append(mapped)
            issue['execution_refs']=normalized
            for ref in issue['execution_refs']:
                if not ref.startswith('/'):continue
                if ref.split('/',2)[1] not in ('schema','graph','functions','trajectory','evaluation','training_reference'):continue
                from jsonpointer import resolve_pointer,JsonPointerException
                try:indexed[ref]=resolve_pointer(payload,ref)
                except (JsonPointerException,KeyError,IndexError,TypeError,ValueError):pass
        checked=validate_review(value,material,indexed,schema,record['functions'],
                               record.get('function_candidates',[]),obligations,
                               evidence_normalizations,evidence_rejections)
        return checked
    try:
        # The review contract lists common shortcut keys, but any concrete
        # pointer that resolves inside the supplied artifacts is also valid.
        # A fixed Literal would reject those paths before validate_packet can
        # resolve and verify them. validate_review still rejects every path
        # that does not exist in the current packet.
        diagnosis, key = s.invoke(client, prompt, payload, OntologyDiagnosis,
                                  validate_packet,cache)
    except s.ModelResponseValidationError as exc:
        s.save(folder / 'review_failure.json', {'status': 'review_protocol_failed',
            'stage': folder.name, 'review_passed': False, 'question_complete': False,
            'error_type': type(exc).__name__, 'request_key': exc.request_key,
            'response_cache_path': exc.cache_path, 'scores_are_partial': True})
        raise
    unique_normalizations={}
    for row in reference_normalizations:
        unique_normalizations[(row['issue_id'],row['requested_ref'],row['effective_ref'])]=row
    s.save(folder / 'reference_normalizations.json',list(unique_normalizations.values()))
    s.save(folder / 'evidence_source_normalizations.json',evidence_normalizations)
    s.save(folder / 'evidence_rejections.json',evidence_rejections)
    s.save(folder / 'judge_model_diagnosis.json', diagnosis)
    s.save(folder / 'suggestion_action_normalizations.json', [
        {'target_kind':item['target_kind'],'target_id':item['target_id'],'requested_action':'add',
         'effective_action':item['action'],'kernel_changed':False,
         'notes':[note for note in item['validation_notes'] if note.startswith('ACTION_NORMALIZED:')]}
        for item in diagnosis['suggestions'] if any(note.startswith('ACTION_NORMALIZED:') for note in item['validation_notes'])])
    s.save(folder / 'issue_link_normalizations.json', [
        {'target_kind':item['target_kind'],'target_id':item['target_id'],'kernel_changed':False,
         'notes':[note for note in item['validation_notes']
                  if note.startswith(('ISSUE_LINK_NORMALIZED:','ISSUE_TARGET_KIND_REVIEW:'))]}
        for item in diagnosis['suggestions']
        if any(note.startswith(('ISSUE_LINK_NORMALIZED:','ISSUE_TARGET_KIND_REVIEW:'))
               for note in item['validation_notes'])])
    diagnosis, deterministic_issues=apply_evidence_obligations(diagnosis,record.get('candidate_evidence'))
    s.save(folder / 'deterministic_evidence_obligations.json',deterministic_issues)
    s.save(folder / 'ontology_evaluation.json', {'version': 'oak-step4-training-reference-v3', 'judge_request_key': key,
           'deterministic_evidence_issue_ids':[item['id'] for item in deterministic_issues],
           'evaluation': record['metrics'], 'task_assessment': diagnosis['task_assessment'],
           'repair_suggestions': partition(diagnosis),
           'blocking_issue_ids': [v['id'] for v in diagnosis['issues'] if v['blocking']]})
    return diagnosis


def stop_receipt(diagnosis, repairs_used, budget, repair_failed=False):
    blocking = [v['id'] for v in diagnosis['issues'] if v['blocking']]
    reason = ('no_blocking_fault' if not blocking else
              'repair_failed' if repair_failed else
              'runtime_intervention_required' if repairs_used == 0 and any(
                  v['category'] == 'executor' and v['blocking'] for v in diagnosis['issues']) else
              'iteration_budget_exhausted' if repairs_used >= budget else 'blocking_fault_remains')
    return {'review_passed': not blocking, 'stop_reason': reason, 'repairs_used': repairs_used,
            'repair_budget': budget, 'blocking_issue_ids': blocking, 'next_round_feedback': partition(diagnosis)}


def suggestion_application(diagnosis, before_schema, before_functions, after_schema, after_functions):
    def index(schema, functions):
        return {'entity_type': {v['id']: v for v in schema['classes']},
                'relation_type': {v['id']: v for k in ('object_properties', 'data_properties') for v in schema[k]},
                'function': {v['id']: v for v in functions}}
    before, after = index(before_schema, before_functions), index(after_schema, after_functions)
    rows = []
    for item in diagnosis.get('suggestions', []):
        old = before[item['target_kind']].get(item['target_id'])
        new = after[item['target_kind']].get(item['target_id'])
        observed = ((old is None and new is not None) if item['action'] == 'add' else
                    (old is not None and new is None) if item['action'] == 'delete' else
                    (old is not None and new is not None and old != new))
        rows.append({'target_kind': item['target_kind'], 'target_id': item['target_id'],
                     'action': item['action'], 'requested_action_observed': observed,
                     'delta_semantics_verified': False})
    return rows
