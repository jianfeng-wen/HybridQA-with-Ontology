"""Declared temporal membership conditions: intent, dataflow and execution checks.

No domain names, answers or question IDs are built in. Version 1 checks explicit
categorical/equality constraints; it does not implement interval arithmetic.
"""
from copy import deepcopy
from typing import Literal

from pydantic import Field

from . import sequential_schema_v4 as s
from .prompt_templates_v6 import load_prompt


def temporal_property(prop):
    return prop.get('semantic_role', '').startswith('temporal_') or prop['datatype'] in ('date', 'dateTime')


class RequiredCondition(s.Strict):
    class_id: str
    property_id: str
    values: list[str] = Field(min_length=1)
    exclude: bool = False
    evidence: list[s.Evidence] = Field(min_length=1)


class TaskContract(s.Strict):
    task: int
    conditions: list[RequiredCondition]
    scope: str
    unsupported_reason: str | None = None


class TaskContracts(s.Strict):
    tasks: list[TaskContract]


class EmptyTemporalReview(s.Strict):
    task: int
    decision: Literal['add_conditions', 'no_temporal_constraint', 'ambiguous']
    contract: TaskContract
    reviewed_entity_ids: list[str]
    evidence: list[s.Evidence] = Field(min_length=1)


class EmptyTemporalReviews(s.Strict):
    reviews: list[EmptyTemporalReview]


INTENT = load_prompt('temporal_intent')


REVIEW_EMPTY = load_prompt('temporal_review')



def fact_context(schema, graph):
    props = {p['id']: p for p in schema['data_properties'] if temporal_property(p)}
    entities = {e['id']: e for e in graph['entities']}
    groups = {}
    for f in graph['data_facts']:
        if f['predicate'] not in props:
            continue
        record = entities[f['subject']]
        for edge in graph['object_facts']:
            if edge['subject'] != record['id'] or edge['predicate'].startswith('TimeCore_'):
                continue
            key = (edge['object'], record['class_id'], f['predicate'])
            groups.setdefault(key, {})[f['id']] = {'entity_id': record['id'], 'label': record['label'],
                'temporal_value': f['value'], 'temporal_fact_id': f['id']}
    contrasts = [{'participant_id': key[0], 'participant_label': entities[key[0]]['label'],
                  'record_class': key[1], 'temporal_property': key[2], 'candidates': list(values.values())}
                 for key, values in groups.items() if len({v['temporal_value'] for v in values.values()}) > 1]
    return {'entities': deepcopy(graph['entities']), 'object_facts': deepcopy(graph['object_facts']),
            'data_facts': deepcopy(graph['data_facts']), 'contrast_groups': contrasts}


def plan(client, tasks, schema, graph, material, folder, *, requirements=None):
    props = {p['id']: p for p in schema['data_properties'] if temporal_property(p)}
    entities = {e['id']: e for e in graph['entities']}
    fact_ids = [f['id'] for f in graph['data_facts'] if f['predicate'] in props]
    if not props:
        result = {t['task']: {'task': t['task'], 'conditions': [], 'scope': 'No declared temporal predicates',
                              'unsupported_reason': None} for t in tasks}
        s.save(folder/'temporal_task_contract.json', {'enabled': False, 'tasks': list(result.values())})
        return result
    task_material = {**material, **{'task:'+str(t['task']): t['question'] for t in tasks}}

    def validate(value, expected_tasks=tasks):
        if [r['task'] for r in value['tasks']] != [t['task'] for t in expected_tasks]:
            raise ValueError('Temporal task contracts must cover the original tasks in order')
        for row in value['tasks']:
            seen = set()
            for cond in row['conditions']:
                signature = (cond['class_id'], cond['property_id'])
                if signature in seen:
                    raise ValueError('Declare each class/property temporal obligation once')
                seen.add(signature)
                prop = props.get(cond['property_id'])
                if prop is None or cond['class_id'] not in {c['id'] for c in schema['classes']}:
                    raise ValueError('Temporal obligation requires actual temporal Schema IDs')
                if not s.subclass(cond['class_id'], prop['domain'], schema):
                    raise ValueError('Temporal obligation has an incompatible property domain')
                for ev in cond['evidence']:
                    if ev['source_id'].startswith('task:') and ev['source_id'] != 'task:'+str(row['task']):
                        raise ValueError('Temporal intent cannot cite another question')
                s.check_evidence(cond['evidence'], task_material)
        return value

    context = fact_context(schema, graph)
    payload = {'tasks': tasks, 'schema': schema, 'temporal_fact_ids': fact_ids, 'fact_context': context,
               'requirements': requirements}
    response, key = s.invoke(client, INTENT, payload,
                             TaskContracts, validate, folder/'cache'/'temporal_intent')
    initial = deepcopy(response)
    empty_ids = {row['task'] for row in response['tasks'] if not row['conditions']}
    reviews, review_key = [], None
    if empty_ids:
        empty_tasks = [t for t in tasks if t['task'] in empty_ids]

        def validate_review(value):
            rows = value['reviews']
            if [r['task'] for r in rows] != [t['task'] for t in empty_tasks]:
                raise ValueError('Review every empty temporal contract in original task order')
            validate({'tasks': [r['contract'] for r in rows]}, empty_tasks)
            for row in rows:
                if row['task'] != row['contract']['task']:
                    raise ValueError('Review task and contract task must agree')
                conds, reason = row['contract']['conditions'], row['contract']['unsupported_reason']
                if (row['decision'] == 'add_conditions') != bool(conds):
                    raise ValueError('Review decision must agree with nonempty conditions')
                if row['decision'] == 'ambiguous' and not (reason and reason.strip()):
                    raise ValueError('Ambiguous temporal scope must block unsupported execution')
                if row['decision'] == 'no_temporal_constraint' and reason:
                    raise ValueError('An unresolved scope must be marked ambiguous, not unconditionally empty')
                if not set(row['reviewed_entity_ids']) <= entities.keys():
                    raise ValueError('Review must cite actual graph entity IDs')
                if any(e['source_id'].startswith('task:') and e['source_id'] != 'task:'+str(row['task'])
                       for e in row['evidence']):
                    raise ValueError('Empty review cannot cite another task')
                s.check_evidence(row['evidence'], task_material)
            return value

        reviewed, review_key = s.invoke(client, REVIEW_EMPTY,
            {**payload, 'tasks': empty_tasks, 'review_trigger': 'initial_conditions_empty'}, EmptyTemporalReviews,
            validate_review, folder/'cache'/'temporal_empty_review')
        reviews = reviewed['reviews']
        replacements = {r['task']: r['contract'] for r in reviews}
        response['tasks'] = [replacements.get(r['task'], r) for r in response['tasks']]
    s.save(folder/'temporal_task_contract.json', {'enabled': True, 'request_key': key, **response,
        'version': 'associated-facts-blind-empty-review-v3', 'initial_tasks': initial['tasks'],
        'empty_reviews': reviews, 'review_request_key': review_key,
        'contrast_group_count': len(context['contrast_groups']),
                                                 'intent_semantics_verified': False, 'uses_gold': False})
    return {row['task']: row for row in response['tasks']}


def _as_list(value):
    return value if isinstance(value, list) else [value]


def guarded_steps(function, guard):
    """Data-carrier dominance, not mere occurrence on a live branch."""
    known = {}

    def guarded(value):
        if isinstance(value, dict) and '$step' in value:
            return known.get(value['$step'], False) and value.get('path', []) in ([], ['entities'])
        if isinstance(value, list):
            return bool(value) and all(guarded(v) for v in value)
        return False

    carriers = {'lookup_entities': 'entity_ids', 'traverse_relations': 'start_entity_ids',
                'project_properties': 'entities', 'filter_categorical': 'entities',
                'filter_numeric': 'entities', 'filter_set_overlap': 'entities',
                'filter_relation_connected': 'entities', 'select_ids': 'items',
                'column_values': 'items', 'select_value': 'items', 'aggregate_values': 'items',
                'format_values': 'items', 'text_span': 'text'}
    for step in function['steps']:
        op, args = step['operator'], step['arguments']
        if step['id'] == guard:
            yes = True
        elif op in ('union_ids', 'intersect_ids'):
            branches = [guarded(v) for v in args['collections']]
            yes = bool(branches) and (all(branches) if op == 'union_ids' else any(branches))
        else:
            yes = guarded(args.get(carriers.get(op, '')))
        known[step['id']] = yes
    return {sid for sid, yes in known.items() if yes}


def validate_conditions(function, schema):
    steps = {st['id']: st for st in function['steps']}
    props = {p['id']: p for p in schema['data_properties']}
    conditions = deepcopy(function.get('temporal_conditions', []))
    declared = {(c['step_id'], c['property_id']) for c in conditions}
    inferred = set()
    for step in function['steps']:
        if step['operator'] != 'filter_categorical':
            continue
        for condition in step['arguments']['conditions']:
            prop = props.get(condition['field'])
            if prop and temporal_property(prop) and (step['id'], prop['id']) not in declared:
                token = (step['id'], prop['id'])
                conditions.append({'step_id': step['id'], 'class_id': prop['domain'],
                    'property_id': prop['id'], 'values': deepcopy(condition['values']),
                    'exclude': condition.get('exclude', False)})
                declared.add(token)
                inferred.add(token)
    result, seen = [], set()
    for cond in conditions:
        token = (cond['step_id'], cond['property_id'])
        if token in seen:
            raise ValueError('TEMPORAL_CONTRACT: duplicate temporal condition')
        seen.add(token)
        prop, step = props.get(cond['property_id']), steps.get(cond['step_id'])
        if (prop is None or not temporal_property(prop) or cond['class_id'] not in {c['id'] for c in schema['classes']}
                or not s.subclass(cond['class_id'], prop['domain'], schema)):
            raise ValueError('TEMPORAL_CONTRACT: condition must use a temporal Schema property on a compatible class')
        if step is None or step['operator'] != 'filter_categorical':
            raise ValueError('TEMPORAL_CONTRACT: v1 needs an actual filter_categorical step; no hidden date comparison')
        matched = [c for c in step['arguments']['conditions'] if c['field'] == cond['property_id']
                   and _as_list(c['values']) == _as_list(cond['values'])
                   and c.get('exclude', False) == cond.get('exclude', False)]
        if not matched:
            raise ValueError('TEMPORAL_CONTRACT: declared field/values/exclude do not match the actual filtering step')
        if not _as_list(cond['values']):
            raise ValueError('TEMPORAL_CONTRACT: empty temporal selector')
        if not {cond['class_id'], cond['property_id']} <= set(function['schema_dependencies']):
            raise ValueError('TEMPORAL_CONTRACT: include condition class and property in schema_dependencies')
        guarded = guarded_steps(function, cond['step_id'])
        if function['output_step'] not in guarded:
            raise ValueError('TEMPORAL_DATAFLOW: condition is dead or an unfiltered branch bypasses the returned result')
        result.append({**deepcopy(cond), 'guarded_steps': guarded, 'inferred_from_program': token in inferred})
    return result


def _rows(value):
    return value.get('entities', []) if isinstance(value, dict) else value if isinstance(value, list) else []


def _entity_ids(value, entities):
    if isinstance(value, dict):
        if 'entities' in value:
            return {r['id'] for r in value['entities'] if isinstance(r, dict) and r.get('id') in entities}
        return {value['id']} if value.get('id') in entities else set()
    if isinstance(value, list):
        return {item for item in value if isinstance(item, str) and item in entities} | {
            row['id'] for row in value if isinstance(row, dict) and row.get('id') in entities}
    return set()


def check_step(plans, step, args, value, parameters, step_values, schema, graph, state):
    """Check real filter inputs/outputs and prevent temporal scope re-expansion."""
    from .oak_runtime_v6 import resolve
    entities = {e['id']: e for e in graph['entities']}
    receipts = []
    for cond in plans:
        token = (cond['step_id'], cond['property_id'])
        if step['id'] == cond['step_id']:
            wanted = _as_list(resolve(cond['values'], parameters, step_values))
            if not wanted or any(not isinstance(v, str) for v in wanted):
                raise ValueError('TEMPORAL_EXECUTION: temporal membership values must be nonempty strings')
            actual = [c for c in args['conditions'] if c['field'] == cond['property_id']
                      and c.get('exclude', False) == cond.get('exclude', False)
                      and _as_list(c['values']) == wanted]
            if not actual:
                raise ValueError('TEMPORAL_EXECUTION: resolved filter does not implement its declaration')
            expected, input_ids = set(), set()
            for row in _rows(args['entities']):
                eid = row.get('id')
                if eid not in entities or not s.subclass(entities[eid]['class_id'], cond['class_id'], schema):
                    raise ValueError('TEMPORAL_EXECUTION: temporal filter input has an incompatible record class')
                input_ids.add(eid)
                truth = {f['value'] for f in graph['data_facts'] if f['subject'] == eid and f['predicate'] == cond['property_id']}
                observed = row.get('properties', row).get(cond['property_id'])
                if observed is None:
                    if truth:
                        raise ValueError('TEMPORAL_EXECUTION: temporal field is absent from input rows; materialize it before filtering')
                    continue
                if len(truth) != 1 or set(_as_list(observed)) != truth:
                    raise ValueError('TEMPORAL_EXECUTION: temporal row value is ambiguous or differs from G')
                matches = bool(truth & set(wanted))
                if matches != cond.get('exclude', False):
                    expected.add(eid)
            selected = _entity_ids(value, entities)
            if not selected <= expected:
                raise ValueError('TEMPORAL_EXECUTION: filter output violates the declared temporal predicate')
            state[token] = selected
            receipts.append({'step_id': step['id'], 'class_id': cond['class_id'],
                             'property_id': cond['property_id'], 'values': wanted,
                             'exclude': cond.get('exclude', False), 'input_count': len(input_ids),
                             'eligible_count': len(expected), 'selected_count': len(selected),
                             'excluded_count': len(input_ids-selected),
                             'inferred_from_program': cond['inferred_from_program'],
                             'verified': True, 'semantics_verified': False})
        if step['id'] in cond['guarded_steps'] and token in state:
            scoped = {eid for eid in _entity_ids(value, entities)
                      if s.subclass(entities[eid]['class_id'], cond['class_id'], schema)}
            if not scoped <= state[token]:
                raise ValueError('TEMPORAL_SCOPE: later operations reintroduced records excluded by a temporal condition')
    return receipts


def require_task_execution(function, result, contract):
    if not function.get('answer_ready', True):
        return
    if contract.get('unsupported_reason'):
        raise ValueError('TEMPORAL_TASK_UNSUPPORTED: '+contract['unsupported_reason'])
    receipts = result.get('temporal_checks', [])
    for expected in contract['conditions']:
        if not any(r.get('verified') and all(r.get(k) == expected[k] for k in ('class_id', 'property_id', 'exclude'))
                   and set(r['values']) == set(expected['values']) for r in receipts):
            raise ValueError('TEMPORAL_TASK_UNENFORCED: no executed condition for '+str({
                k: expected[k] for k in ('class_id', 'property_id', 'values', 'exclude')}))
