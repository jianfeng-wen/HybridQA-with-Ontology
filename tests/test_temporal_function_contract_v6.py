import json
from copy import deepcopy

import pytest

from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_composer_v6 import compose
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.temporal_function_contract_v6 import plan, require_task_execution
from fibo_hybridqa.typed_composition_v6 import compile_function


def fixture():
    material = {'p': 'Appointment Alpha is active. Appointment Beta has ended. Both concern one employer.'}
    ev = [{'source_id': 'p', 'quote': material['p']}]

    def element(identifier, **fields):
        return {'id': identifier, 'label': identifier, 'description': identifier, 'evidence': ev, **fields}

    schema = policy.check_schema({'classes': [element('Appointment'), element('Employer')],
        'object_properties': [element('employer', domain='Appointment', range='Employer', semantic_role='employer')],
        'data_properties': [element('status', domain='Appointment', datatype='string', semantic_role='temporal_status'),
                            element('labelText', domain='Appointment', datatype='string', semantic_role='label')],
        'constraints': []}, material)
    graph = {'entities': [{'id': i, 'class_id': c, 'label': label, 'evidence': ev}
                          for i, c, label in [('a', 'Appointment', 'Alpha'), ('b', 'Appointment', 'Beta'),
                                              ('o', 'Employer', 'Employer')]],
             'object_facts': [{'id': 'r'+i, 'subject': i, 'predicate': 'employer', 'object': 'o', 'evidence': ev}
                              for i in ['a', 'b']],
             'data_facts': [{'id': 'd'+str(n), 'subject': i, 'predicate': p, 'value': v, 'evidence': ev}
                            for n, (i, p, v) in enumerate([('a', 'status', 'active'), ('b', 'status', 'ended'),
                                                         ('a', 'labelText', 'Alpha'), ('b', 'labelText', 'Beta')])],
             'issues': []}
    function = s.FunctionDef.model_validate({'id': 'active_records', 'label': 'Scoped records',
        'description': 'Return labels after a temporal status filter.', 'evidence': ev,
        'parameters': [{'name': 'wanted', 'kind': 'string', 'description': 'Requested status',
                        'slot': {'type': 'string', 'description': 'Requested status'}}],
        'steps': [{'id': 'rows', 'operator': 'lookup_entities', 'arguments': {'entity_types': ['Appointment']}},
                  {'id': 'guard', 'operator': 'filter_categorical', 'arguments': {
                      'entities': {'$step': 'rows'}, 'conditions': [{'field': 'status', 'values': [{'$param': 'wanted'}]}]}},
                  {'id': 'values', 'operator': 'column_values', 'arguments': {'items': {'$step': 'guard'}, 'field': 'labelText'}}],
        'output_step': 'values', 'output_kind': 'list', 'schema_dependencies': ['Appointment', 'status', 'labelText', 'employer'],
        'temporal_conditions': [{'step_id': 'guard', 'class_id': 'Appointment', 'property_id': 'status',
                                  'values': [{'$param': 'wanted'}]}]}).model_dump()
    return schema, graph, function, material


def contract():
    return {'task': 88, 'conditions': [{'class_id': 'Appointment', 'property_id': 'status',
                                       'values': ['active'], 'exclude': False}], 'unsupported_reason': None}


def test_real_filter_receipt_checks_current_and_ended_distractors():
    sc, graph, fn, _ = fixture()
    result = run_function(compile_function(fn, sc)[0], {'wanted': 'active'}, sc, graph)
    assert result['value'] == ['Alpha']
    receipt = result['temporal_checks'][0]
    assert receipt['verified'] and receipt['input_count'] == 2 and receipt['selected_count'] == 1
    assert receipt['excluded_count'] == 1
    require_task_execution(fn, result, contract())


def test_dead_temporal_branch_is_rejected_before_execution():
    sc, _, fn, _ = fixture()
    fn['steps'][-1]['arguments']['items'] = {'$step': 'rows'}
    with pytest.raises(ValueError, match='TEMPORAL_DATAFLOW'):
        compile_function(fn, sc)


def test_declaration_cannot_claim_the_opposite_filter():
    sc, _, fn, _ = fixture()
    fn['temporal_conditions'][0]['exclude'] = True
    with pytest.raises(ValueError, match='do not match'):
        compile_function(fn, sc)


@pytest.mark.parametrize('op,valid', [('union_ids', False), ('intersect_ids', True)])
def test_unfiltered_or_branch_cannot_bypass_the_condition(op, valid):
    sc, graph, fn, _ = fixture()
    fn['steps'][2:2] = [
        {'id': 'kept', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'guard'}}},
        {'id': 'all_ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'rows'}}},
        {'id': 'combined', 'operator': op, 'arguments': {'collections': [{'$step': 'kept'}, {'$step': 'all_ids'}]}},
        {'id': 'restored', 'operator': 'lookup_entities', 'arguments': {'entity_ids': {'$step': 'combined'}, 'fuzzy': False}},
    ]
    fn['steps'][-1]['arguments']['items'] = {'$step': 'restored'}
    if valid:
        assert run_function(compile_function(fn, sc)[0], {'wanted': 'active'}, sc, graph)['value'] == ['Alpha']
    else:
        with pytest.raises(ValueError, match='TEMPORAL_DATAFLOW'):
            compile_function(fn, sc)


def test_reexpansion_through_a_shared_participant_does_not_restore_excluded_records():
    sc, graph, fn, _ = fixture()
    fn['steps'][2:2] = [
        {'id': 'ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'guard'}}},
        {'id': 'owners', 'operator': 'traverse_relations', 'arguments': {'start_entity_ids': {'$step': 'ids'},
          'relation_types': ['employer'], 'include_starting_entities': False}},
        {'id': 'owner_ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'owners'}}},
        {'id': 'back', 'operator': 'traverse_relations', 'arguments': {'start_entity_ids': {'$step': 'owner_ids'},
          'relation_types': ['employer'], 'direction': 'incoming', 'include_starting_entities': False}},
    ]
    fn['steps'][-1]['arguments']['items'] = {'$step': 'back'}
    body, _ = compile_function(fn, sc)
    with pytest.raises(ValueError, match='TEMPORAL_SCOPE'):
        run_function(body, {'wanted': 'active'}, sc, graph)


def test_forged_record_temporal_values_are_compared_with_actual_graph_facts():
    sc, graph, fn, _ = fixture()
    fn['parameters'] = [{'name': 'records', 'kind': 'entity_records', 'class_id': 'Appointment', 'description': 'Observed records'},
                        fn['parameters'][0]]
    fn['steps'] = fn['steps'][1:]
    fn['steps'][0]['arguments']['entities'] = {'$param': 'records'}
    forged = [{'id': 'b', 'type': 'Appointment', 'properties': {'status': 'active', 'labelText': 'Beta'}}]
    with pytest.raises(ValueError, match='differs from G'):
        run_function(compile_function(fn, sc)[0], {'records': forged, 'wanted': 'active'}, sc, graph)


def test_task_obligation_rejects_a_different_status_even_if_execution_succeeds():
    sc, graph, fn, _ = fixture()
    result = run_function(fn, {'wanted': 'ended'}, sc, graph)
    with pytest.raises(ValueError, match='TEMPORAL_TASK_UNENFORCED'):
        require_task_execution(fn, result, contract())


def test_an_actual_temporal_filter_cannot_opt_out_of_execution_checks():
    sc, graph, fn, _ = fixture()
    fn['temporal_conditions'] = []
    result = run_function(compile_function(fn, sc)[0], {'wanted': 'active'}, sc, graph)
    assert result['value'] == ['Alpha']
    assert result['temporal_checks'][0]['inferred_from_program']
    require_task_execution(fn, result, contract())
    fn['steps'][-1]['arguments']['items'] = {'$step': 'rows'}
    with pytest.raises(ValueError, match='TEMPORAL_DATAFLOW'):
        compile_function(fn, sc)


def test_composer_cannot_drop_an_independent_temporal_obligation_on_repair(tmp_path):
    sc, graph, good, material = fixture()
    bad = deepcopy(good)
    bad['temporal_conditions'] = []
    bad['parameters'] = []
    bad['steps'] = [bad['steps'][0], bad['steps'][-1]]
    bad['steps'][-1]['arguments']['items'] = {'$step': 'rows'}

    class Client:
        def __init__(self):
            self.env, self.protocol, self.attempt = {}, 'fake', 0

        def complete(self, prompt, payload):
            if 'slot_specs' in payload:
                return json.dumps({'slots': {'wanted': {'value': 'active', 'evidence': 'active',
                                                        'basis': 'explicit'}}}), {}, 'stop'
            if payload['output_schema']['title'] == 'TaskContracts':
                required = contract()
                required['scope'] = 'Active appointments'
                required['conditions'][0]['evidence'] = [{'source_id': 'task:88', 'quote': 'active'}]
                return json.dumps({'tasks': [required]}), {}, 'stop'
            self.attempt += 1
            body = bad if self.attempt == 1 else good
            return json.dumps({'function_patch': {'upsert': [body], 'remove_ids': [],
                'tests': [{'function_id': body['id'], 'arguments': {} if self.attempt == 1 else {'wanted': 'active'},
                           'purpose': 'Current scope'}],
                'rationale': 'Reusable status filtering'}, 'test_tasks': [88], 'unsupported': []}), {}, 'stop'

    functions, records = compose(Client(), 'Compose', {'tasks': [{'task': 88, 'question': 'List active appointments'}]},
        sc, graph, [], material, tmp_path, lambda _: 'List active appointments', max_rounds=2)
    assert len(functions) == 1 and records[0]['status'] == 'passed'
    assert records[0]['temporal_task_contract_passed']
    history = json.loads((tmp_path/'catalog_validation.json').read_text(encoding='utf-8'))
    assert history['rounds'][0]['execution_tests'][0]['status'] == 'failed'
    assert 'TEMPORAL_TASK_UNENFORCED' in history['rounds'][0]['execution_tests'][0]['error']


@pytest.mark.parametrize('decision', ['add_conditions', 'no_temporal_constraint', 'ambiguous'])
def test_empty_temporal_conditions_receive_associated_fact_review(tmp_path, decision):
    sc, graph, _, material = fixture()
    task = {'task': 88, 'question': 'List the relevant appointments'}

    class Client:
        env, protocol = {}, 'fake'

        def __init__(self):
            self.titles = []

        def complete(self, prompt, payload):
            self.titles.append(payload['output_schema']['title'])
            context = payload['fact_context']
            assert context['object_facts'] == graph['object_facts']
            assert context['data_facts'] == graph['data_facts']
            assert context['contrast_groups'][0]['participant_id'] == 'o'
            assert payload['temporal_fact_ids'][0] == graph['data_facts'][0]['id']
            assert context['data_facts'][0]['subject'] == 'a'
            assert 'temporal_facts' not in payload  # Full source facts appear once, with IDs as references.
            initial = {'task': 88, 'conditions': [], 'scope': 'No explicit date', 'unsupported_reason': None}
            if payload['output_schema']['title'] == 'TaskContracts':
                return json.dumps({'tasks': [initial]}), {}, 'stop'
            assert 'initial_empty_contracts' not in payload
            assert payload['review_trigger'] == 'initial_conditions_empty'
            reviewed = deepcopy(initial)
            if decision == 'add_conditions':
                reviewed['conditions'] = [{**contract()['conditions'][0],
                    'evidence': [{'source_id': 'p', 'quote': 'Appointment Alpha is active.'}]}]
            if decision == 'ambiguous':
                reviewed['unsupported_reason'] = 'Scope is not resolved by the source and question'
            return json.dumps({'reviews': [{'task': 88, 'decision': decision, 'contract': reviewed,
                'reviewed_entity_ids': ['a', 'b', 'o'],
                'evidence': [{'source_id': 'task:88', 'quote': task['question']}]}]}), {}, 'stop'

    client = Client()
    result = plan(client, [task], sc, graph, material, tmp_path)
    assert client.titles == ['TaskContracts', 'EmptyTemporalReviews']
    assert bool(result[88]['conditions']) == (decision == 'add_conditions')
    assert bool(result[88]['unsupported_reason']) == (decision == 'ambiguous')
    saved = json.loads((tmp_path/'temporal_task_contract.json').read_text(encoding='utf-8'))
    assert saved['initial_tasks'][0]['conditions'] == [] and saved['empty_reviews']


def test_empty_review_cannot_silently_invent_entities(tmp_path):
    sc, graph, _, material = fixture()

    class Client:
        env, protocol = {}, 'fake'

        def complete(self, prompt, payload):
            row = {'task': 88, 'conditions': [], 'scope': 'All appointments', 'unsupported_reason': None}
            if payload['output_schema']['title'] == 'TaskContracts':
                return json.dumps({'tasks': [row]}), {}, 'stop'
            return json.dumps({'reviews': [{'task': 88, 'decision': 'no_temporal_constraint', 'contract': row,
                'reviewed_entity_ids': ['invented'], 'evidence': [{'source_id': 'p', 'quote': 'Alpha'}]}]}), {}, 'stop'

    with pytest.raises(s.ModelResponseValidationError, match='actual graph entity'):
        plan(Client(), [{'task': 88, 'question': 'List all appointments'}], sc, graph, material, tmp_path)
