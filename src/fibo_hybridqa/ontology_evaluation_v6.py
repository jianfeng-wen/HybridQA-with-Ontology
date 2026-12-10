"""Post-Eval OaK-style review, structured repair partitioning and stop receipts."""
from typing import Literal
from pydantic import Field
from . import sequential_schema_v4 as s
from .judge_v4 import Diagnosis, validate_diagnosis, execution_index
from .graph_bindings_v4 import binding_issues
from .matching_policy_v6 import catalog
from .function_semantic_audit_v6 import audit, graph_value_observations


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


def validate_review(value, material, execution, schema, functions, candidates=(), obligations=()):
    value = OntologyDiagnosis.model_validate(value).model_dump()
    for issue in value['issues']:
        unknown=set(issue['execution_refs'])-execution.keys()
        if unknown:
            from difflib import get_close_matches
            nearby={key:get_close_matches(key,execution.keys(),n=3,cutoff=.3) for key in sorted(unknown)}
            raise ValueError('Issue '+issue['id']+': unknown execution_refs '+str(nearby)+
                             '. Use exact listed keys or valid JSON Pointers into the supplied artifacts.')
        for evidence in issue['evidence']:
            source_id, quote = evidence['source_id'], evidence['quote']
            if source_id not in material:
                destination = ('Use execution_refs=["'+source_id+'"] and remove this item from evidence.'
                               if source_id in execution else
                               'Use an exact key from review_contract.original_source_ids for evidence, '
                               'or a key from execution_index in execution_refs.')
                raise ValueError('Issue '+issue['id']+': source_id='+source_id+
                                 ' is not an original source ID. '+destination+
                                 ' Do not quote serialized graph records as original text.')
            if not quote.strip() or quote not in material[source_id]:
                raise ValueError('Issue '+issue['id']+': quote is not a verbatim substring of source_id='
                                 +source_id+'. Copy the original wording exactly, without adding labels, '
                                 'normalizing dates or inventing punctuation. For graph/execution values use execution_refs.')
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
    for issue in value['issues']:
        if issue['blocking'] and issue['category'] in ('schema', 'function', 'function_coverage'):
            allowed = {'entity_type', 'relation_type'} if issue['category'] == 'schema' else {'function'}
            if not any(issue['id'] in v['issue_ids'] and v['target_kind'] in allowed for v in value['suggestions']):
                raise ValueError('Blocking schema/function issues require a structured repair suggestion of the correct target kind')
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
                     function_semantic_audit=semantic_audit, graph_value_observations=value_audit)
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
    s.save(folder / 'graph_value_observations.json', value_audit)
    def validate_packet(value):
        indexed=dict(execution)
        for issue in value['issues']:
            for ref in issue['execution_refs']:
                if not ref.startswith('/'):continue
                if ref.split('/',2)[1] not in ('schema','graph','functions','trajectory','evaluation','training_reference'):continue
                from jsonpointer import resolve_pointer,JsonPointerException
                try:indexed[ref]=resolve_pointer(payload,ref)
                except (JsonPointerException,KeyError,IndexError,TypeError,ValueError):pass
        checked=validate_review(value,material,indexed,schema,record['functions'],
                               record.get('function_candidates',[]),obligations)
        return checked
    from pydantic import create_model,Field
    from typing import Literal
    from .judge_v4 import Issue
    addresses=payload['review_contract']['execution_refs']
    choices=tuple(sorted(set(addresses)|set(addresses.values()),key=lambda ref:(not ref.startswith(('agent:','test:')),len(ref),ref)))
    reference_type=Literal[choices]
    packet_issue=create_model('PacketIssue',__base__=Issue,execution_refs=(list[reference_type],Field(default_factory=list)))
    packet_diagnosis=create_model('PacketDiagnosis',__base__=OntologyDiagnosis,issues=(list[packet_issue],...))
    try:
        diagnosis, key = s.invoke(client, prompt, payload, packet_diagnosis,
                                  validate_packet,cache)
    except s.ModelResponseValidationError as exc:
        s.save(folder / 'review_failure.json', {'status': 'review_protocol_failed',
            'stage': folder.name, 'review_passed': False, 'question_complete': False,
            'error_type': type(exc).__name__, 'request_key': exc.request_key,
            'response_cache_path': exc.cache_path, 'scores_are_partial': True})
        raise
    s.save(folder / 'judge_model_diagnosis.json', diagnosis)
    s.save(folder / 'suggestion_action_normalizations.json', [
        {'target_kind':item['target_kind'],'target_id':item['target_id'],'requested_action':'add',
         'effective_action':item['action'],'kernel_changed':False,
         'notes':[note for note in item['validation_notes'] if note.startswith('ACTION_NORMALIZED:')]}
        for item in diagnosis['suggestions'] if any(note.startswith('ACTION_NORMALIZED:') for note in item['validation_notes'])])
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
