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


class TaskAssessment(s.Strict):
    verdict: Literal['supported', 'unsupported', 'ambiguous']
    reason: str = Field(min_length=1)
    reference_alignment: str = Field(min_length=1)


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


def validate_review(value, material, execution, schema, functions, candidates=()):
    value = OntologyDiagnosis.model_validate(value).model_dump()
    for issue in value['issues']:
        for evidence in issue['evidence']:
            source_id, quote = evidence['source_id'], evidence['quote']
            if source_id not in material:
                destination = ('Use execution_refs=["'+source_id+'"] and remove this item from evidence.'
                               if source_id in execution else
                               'Use an exact key from evidence_reference_policy.source_ids for evidence, '
                               'or a key from execution_index in execution_refs.')
                raise ValueError('Issue '+issue['id']+': source_id='+source_id+
                                 ' is not an original source ID. '+destination+
                                 ' Do not quote serialized graph records as original text.')
            if not quote.strip() or quote not in material[source_id]:
                raise ValueError('Issue '+issue['id']+': quote is not a verbatim substring of source_id='
                                 +source_id+'. Copy the original wording exactly, without adding labels, '
                                 'normalizing dates or inventing punctuation. For graph/execution values use execution_refs.')
    validate_diagnosis(value, material, execution)
    targets = {'entity_type': {v['id'] for v in schema['classes']},
               'relation_type': {v['id'] for k in ('object_properties', 'data_properties') for v in schema[k]},
               'function': {v['id'] for v in functions}}
    issue_ids = {v['id'] for v in value['issues']}
    if (value['task_assessment']['verdict'] == 'unsupported'
            and not any(v['blocking'] for v in value['issues'])):
        raise ValueError('An unsupported task path must identify a blocking fault')
    for suggestion in value['suggestions']:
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
            raise ValueError('An existing kernel artifact needs modify, not add: '+suggestion['target_id'])
        if suggestion['action'] != 'delete' and not suggestion['delta']:
            raise ValueError('Add/modify suggestions require a concrete definition delta')
    for issue in value['issues']:
        if issue['blocking'] and issue['category'] in ('schema', 'function', 'function_coverage'):
            allowed = {'entity_type', 'relation_type'} if issue['category'] == 'schema' else {'function'}
            if not any(issue['id'] in v['issue_ids'] and v['target_kind'] in allowed for v in value['suggestions']):
                raise ValueError('Blocking schema/function issues require a structured repair suggestion of the correct target kind')
    return value


def review(client, prompt, source, question, reference, schema, record, requirements,
           coverage, material, cache, folder):
    semantic_audit = audit(record.get('function_candidates', record['functions']), record['tests'])
    value_audit = graph_value_observations(record['graph'])
    execution = execution_index(record, schema)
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
    payload = {'question': question, 'source': source, 'training_reference': reference,
               'requirements': requirements, 'requirement_coverage': coverage,
               'schema': schema, 'graph': record['graph'], 'functions': record['functions'],
               'function_candidates': record.get('function_candidates', record['functions']),
               'catalog_validation': record.get('catalog_validation', {}),
               'function_tests': record['tests'], 'agent_trace': record['trace'],
               'evaluation': record['metrics'], 'function_semantic_audit': semantic_audit,
               'graph_value_observations': value_audit,
               'repair_target_inventory': repair_targets(schema, record['functions'], record.get('function_candidates', [])),
               'new_target_policy': 'An absent artifact can only be added, with a concrete definition. Existing artifacts can be modified or deleted.',
               'evidence_reference_policy': {
                   'source_ids': sorted(material),
                   'source_quotes': 'Only verbatim substrings of the ORIGINAL table cell or passage under that source ID.',
                   'execution_refs': 'Use exact execution_index keys for graph facts, question, catalog and traces. Never place those keys in evidence.source_id.',
                   'example': {'execution_refs': ['question', 'catalog_validation'], 'evidence': []}},
               'operator_contracts': catalog(), 'execution_index': execution}
    s.save(folder / 'function_semantic_audit.json', semantic_audit)
    s.save(folder / 'graph_value_observations.json', value_audit)
    try:
        diagnosis, key = s.invoke(client, prompt, payload, OntologyDiagnosis,
            lambda v: validate_review(v, material, execution, schema, record['functions'],
                                      record.get('function_candidates', [])), cache)
    except s.ModelResponseValidationError as exc:
        s.save(folder / 'review_failure.json', {'status': 'review_protocol_failed',
            'stage': folder.name, 'review_passed': False, 'question_complete': False,
            'error_type': type(exc).__name__, 'request_key': exc.request_key,
            'response_cache_path': exc.cache_path, 'scores_are_partial': True})
        raise
    s.save(folder / 'ontology_evaluation.json', {'version': 'oak-step4-v1', 'judge_request_key': key,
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
