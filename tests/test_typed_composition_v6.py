"""Type-directed lowering and independent, source-backed function admission."""
import json
from copy import deepcopy

import pytest
from test_ontology_evaluation_v6 import fixture

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v6 import check_proposal
from fibo_hybridqa.function_composer_v6 import compose
from fibo_hybridqa.function_models_v4 import HELPERS
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.typed_composition_v6 import catalog, compile_function


def domain():
    sc, graph = fixture()
    sc['object_properties'].append({'id': 'related', 'domain': 'Team', 'range': 'Team',
        'label': 'Related', 'description': 'Related team', 'semantic_role': 'related_team',
        'evidence': [{'source_id': 'text', 'quote': 'Teams'}]})
    graph['data_facts'].append({'id': 'd2', 'subject': 'b', 'predicate': 'region',
        'value': 'Northern Europe', 'unit': None, 'evidence': [{'source_id': 'text', 'quote': 'Teams'}]})
    graph['object_facts'] = [{'id': 'r', 'subject': 'a', 'predicate': 'related', 'object': 'b',
                             'evidence': [{'source_id': 'text', 'quote': 'Teams'}]}]
    return sc, graph


def function(name='readRegions'):
    return s.FunctionDef.model_validate({'id': name, 'label': name, 'description': 'Read regions of teams.',
        'parameters': [], 'evidence': [{'source_id': 'text', 'quote': 'Teams'}],
        'schema_dependencies': ['Team', 'region', 'related'], 'output_kind': 'list',
        'steps': [{'id': 'teams', 'operator': 'lookup_entities', 'arguments': {'entity_types': ['Team']}},
                  {'id': 'values', 'operator': 'column_values',
                   'arguments': {'items': {'$step': 'teams'}, 'field': 'region'}}],
        'output_step': 'values'}).model_dump()


def test_catalog_covers_every_operator_and_precise_helper_results():
    contracts = catalog()
    assert set(HELPERS) <= contracts.keys()
    assert contracts['select_ids']['output_type'] == 'ids'
    assert contracts['traverse_relations']['input_types']['start_entity_ids'] == 'ids'
    assert contracts['traverse_relations']['output_type'] == 'entities'
    assert 'len(values)==len(selectors)' in contracts['query_bindings']['semantics']
    assert contracts['column_values']['input_types']['items'] == 'rows'


def test_record_to_id_adapter_executes_and_preserves_source_evidence():
    sc, graph = domain()
    fn = function()
    fn['steps'].insert(1, {'id': 'related', 'operator': 'traverse_relations',
        'arguments': {'start_entity_ids': {'$step': 'teams'}, 'relation_types': ['related'],
                      'include_starting_entities': False}})
    fn['steps'][-1]['arguments']['items'] = {'$step': 'related'}
    original = deepcopy(fn)
    compiled, audit = compile_function(fn, sc)
    assert fn == original
    assert audit['adaptations'][0]['conversion'] == 'select_ids'
    result = run_function(compiled, {}, sc, graph)
    assert result['value'] == ['Northern Europe'] and {'r', 'd2'} <= set(result['fact_ids'])
    assert any(t['operator'] == 'select_ids' for t in result['trace'])


def test_known_id_list_to_rows_is_exact_lookup_not_fuzzy_matching():
    sc, graph = domain()
    fn = function()
    fn['steps'].insert(1, {'id': 'ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'teams'}}})
    fn['steps'][-1]['arguments']['items'] = {'$step': 'ids'}
    compiled, audit = compile_function(fn, sc)
    assert audit['adaptations'][0]['conversion'] == 'lookup_entities'
    adapter = next(t for t in compiled['steps'] if t['id'].startswith('adapt_'))
    assert adapter['arguments']['fuzzy'] is False
    assert run_function(compiled, {}, sc, graph)['value'] == ['Southern Europe', 'Northern Europe']


def test_single_entity_parameter_is_wrapped_without_inventing_identity():
    sc, graph = domain()
    fn = function()
    fn['parameters'] = [{'name': 'team', 'kind': 'entity', 'description': 'Observed team', 'class_id': 'Team'}]
    fn['steps'][0] = {'id': 'teams', 'operator': 'traverse_relations', 'arguments': {
        'start_entity_ids': {'$param': 'team'}, 'relation_types': ['related'], 'include_starting_entities': False}}
    compiled, audit = compile_function(fn, sc)
    assert audit['adaptations'][0]['conversion'] == 'id_to_ids'
    assert run_function(compiled, {'team': 'a'}, sc, graph)['value'] == ['Northern Europe']


def test_compilation_is_idempotent():
    sc, _ = domain()
    fn = function()
    fn['steps'].insert(1, {'id': 'ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'teams'}}})
    fn['steps'][-1]['arguments']['items'] = {'$step': 'ids'}
    first, _ = compile_function(fn, sc)
    second, audit = compile_function(first, sc)
    assert first == second and audit['adaptations'] == []


def test_scalar_values_are_not_guessed_to_be_entity_ids():
    sc, _ = domain()
    fn = function()
    fn['steps'].append({'id': 'bad', 'operator': 'traverse_relations',
        'arguments': {'start_entity_ids': {'$step': 'values'}, 'relation_types': ['related']}})
    fn['output_step'] = 'bad'
    with pytest.raises(ValueError):
        compile_function(fn, sc)


def test_id_union_deduplicates_actual_ids_and_carries_provenance():
    sc, graph = domain()
    fn = function()
    fn.update(answer_ready=False, output_step='union')
    fn['steps'] = fn['steps'][:1] + [
        {'id': 'ids', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'teams'}}},
        {'id': 'union', 'operator': 'union_ids', 'arguments': {'collections': [{'$step': 'ids'}, {'$step': 'ids'}]}}]
    compiled, _ = compile_function(fn, sc)
    result = run_function(compiled, {}, sc, graph)
    assert result['value'] == ['a', 'b'] and result['fact_ids']
    compiled['steps'][-1]['arguments']['collections'] = [['madeUpID']]
    with pytest.raises(ValueError, match='actual graph entity IDs'):
        run_function(compiled, {}, sc, graph)


def test_id_intersection_enforces_both_sets_instead_of_broadening_scope():
    sc, graph = domain()
    fn = function()
    fn.update(answer_ready=False, output_step='intersection')
    fn['parameters'] = [{'name': 'selected', 'kind': 'entity_ids', 'description': 'Observed target IDs'}]
    fn['steps'] = fn['steps'][:1] + [
        {'id': 'allIds', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'teams'}}},
        {'id': 'intersection', 'operator': 'intersect_ids',
         'arguments': {'collections': [{'$param': 'selected'}, {'$step': 'allIds'}]}}]
    compiled, _ = compile_function(fn, sc)
    result = run_function(compiled, {'selected': ['b']}, sc, graph)
    assert result['value'] == ['b'] and result['fact_ids']


def specialized():
    fn = function()
    fn['steps'].insert(1, {'id': 'category', 'operator': 'filter_categorical', 'arguments': {
        'entities': {'$step': 'teams'}, 'conditions': [{'field': 'region', 'values': ['Southern Europe']}]}})
    fn['steps'][-1]['arguments']['items'] = {'$step': 'category'}
    fn['fixed_filters'] = [{'step_id': 'category', 'field': 'region', 'values': ['Southern Europe'],
        'rationale': 'This function represents the declared regional category.',
        'evidence': [{'source_id': 'text', 'quote': 'Southern Europe grouping'}]}]
    return fn


def test_declared_categorical_specialization_is_audited_and_executable():
    sc, graph = domain()
    fn, _ = compile_function(specialized(), sc)
    proposal = {'upsert': [fn], 'remove_ids': [], 'rationale': 'Domain specialization', 'tests': [
        {'function_id': fn['id'], 'arguments': {}, 'purpose': 'Execute category selection'}]}
    check_proposal([], proposal, sc, {'text': 'Teams. Southern Europe grouping'}, graph)
    assert run_function(fn, {}, sc, graph)['value'] == ['Southern Europe']


@pytest.mark.parametrize('bad', ['quote', 'entity_name', 'unmatched_condition'])
def test_fixed_category_declaration_cannot_bypass_source_and_identity_guards(bad):
    sc, graph = domain()
    fn = specialized()
    if bad == 'quote':
        fn['fixed_filters'][0]['evidence'][0]['quote'] = 'fabricated'
    elif bad == 'entity_name':
        fn['fixed_filters'][0]['values'] = ['Alpha FC']
        fn['steps'][1]['arguments']['conditions'][0]['values'] = ['Alpha FC']
    else:
        fn['fixed_filters'][0]['field'] = 'absentProperty'
    fn, _ = compile_function(fn, sc)
    proposal = {'upsert': [fn], 'remove_ids': [], 'rationale': 'Test', 'tests': [
        {'function_id': fn['id'], 'arguments': {}, 'purpose': 'Execute'}]}
    with pytest.raises(ValueError):
        check_proposal([], proposal, sc, {'text': 'Teams. Southern Europe grouping'}, graph)


def test_categorical_single_parameter_is_lowered_to_a_value_list():
    sc, graph = domain()
    fn = specialized()
    fn['fixed_filters'] = []
    fn['parameters'] = [{'name': 'region', 'kind': 'string', 'description': 'Requested region',
                         'slot': {'type': 'string', 'description': 'Region'}}]
    fn['steps'][1]['arguments']['conditions'][0]['values'] = {'$param': 'region'}
    compiled, audit = compile_function(fn, sc)
    assert any(a['conversion'] == 'scalar_to_list' for a in audit['adaptations'])
    assert run_function(compiled, {'region': 'Southern Europe'}, sc, graph)['value'] == ['Southern Europe']


def test_invalid_query_semantics_are_rejected_instead_of_rewritten_to_union():
    sc, _ = domain()
    fn = function()
    fn['steps'][-1] = {'id': 'values', 'operator': 'query_bindings', 'arguments':
        {'root': 'Team', 'selectors': [], 'output': ['region'], 'values': [[], []]}}
    with pytest.raises(ValueError, match='one value per selector'):
        compile_function(fn, sc)


def test_literal_query_output_is_rejected_as_ids_before_graph_execution():
    sc, _ = domain()
    fn = function()
    fn['steps'][0] = {'id': 'teams', 'operator': 'query_bindings', 'arguments': {
        'root': 'Team', 'selectors': [], 'output': ['region'], 'values': []}}
    fn['steps'].insert(1, {'id': 'literalIds', 'operator': 'lookup_entities',
                           'arguments': {'entity_ids': {'$step': 'teams'}}})
    fn['steps'][-1]['arguments']['items'] = {'$step': 'literalIds'}
    with pytest.raises(ValueError, match='requires entity IDs, not literal values'):
        compile_function(fn, sc)


def test_query_selector_on_a_dead_branch_is_not_a_valid_constraint():
    sc, _ = domain()
    fn = function()
    fn['parameters'] = [{'name': 'teamName', 'kind': 'string', 'description': 'Requested team',
                         'slot': {'type': 'string', 'description': 'Team name'}}]
    fn['steps'].insert(0, {'id': 'unusedTarget', 'operator': 'lookup_entities', 'arguments': {
        'entity_types': ['Team'], 'name_query': {'$param': 'teamName'}}})
    with pytest.raises(ValueError, match='do not influence output: teamName'):
        compile_function(fn, sc)


class Client:
    protocol = 'test'

    def __init__(self, repair=False):
        self.env = {'OPENAI_MODEL': 'offline'}
        self.calls, self.repair = [], repair

    def complete(self, prompt, payload):
        self.calls.append(payload)
        good, bad = function(), function('badQuery')
        bad['steps'][-1] = {'id': 'values', 'operator': 'query_bindings', 'arguments':
            {'root': 'Team', 'selectors': [], 'output': ['region'], 'values': [[], []]}}
        if self.repair and len(self.calls) > 1:
            assert payload['previous_functions'][0]['id'] == good['id']
            assert any(e['function_id'] == 'badQuery' for e in payload['pending_functions'])
            assert next(e for e in payload['pending_functions'] if e['function_id'] == 'badQuery')['candidate']['id'] == 'badQuery'
            fns = [function('badQuery')]
        else:
            fns = [good, bad]
        tests = [{'function_id': f['id'], 'arguments': {}, 'purpose': 'Execute domain function',
                  'expectation': 'nonempty'} for f in fns]
        return json.dumps({'function_patch': {'upsert': fns, 'tests': tests, 'rationale': 'Patterns'},
                           'test_tasks': [1] * len(tests), 'unsupported': []}), {}, 'stop'


@pytest.mark.parametrize('repair', [False, True])
def test_independent_admission_and_targeted_repair_preserve_working_tools(tmp_path, repair):
    sc, graph = domain()
    client = Client(repair)
    before = deepcopy((sc, graph))
    library, tests = compose(client, 'Compose functions.', {'tasks': [{'task': 1, 'question': 'Which regions?'}]},
        sc, graph, [], {'text': 'Teams'}, tmp_path, lambda _: 'Which regions?', max_rounds=2)
    assert 'readRegions' in {f['id'] for f in library}
    assert ('badQuery' in {f['id'] for f in library}) == repair
    assert tests and all(t['status'] == 'passed' for t in tests)
    assert (sc, graph) == before
    report = json.loads((tmp_path/'catalog_validation.json').read_text(encoding='utf-8'))
    assert report['complete_task_tests'] == [1] and report['blocking_tasks'] == []
    assert report['uses_gold'] is False


def test_malformed_body_does_not_discard_an_independent_valid_function(tmp_path):
    class Malformed(Client):
        def complete(self, prompt, payload):
            raw, usage, stop = super().complete(prompt, payload)
            response = json.loads(raw)
            response['function_patch']['upsert'][1]['evidence'] = ['not a citation object']
            return json.dumps(response), usage, stop
    sc, graph = domain()
    lib, _ = compose(Malformed(), 'Compose.', {'tasks': [{'task': 1, 'question': 'Regions?'}]},
                     sc, graph, [], {'text': 'Teams'}, tmp_path, lambda _: 'Regions?', max_rounds=1)
    assert [f['id'] for f in lib] == ['readRegions']


@pytest.mark.parametrize('provisional', [False, True])
def test_existing_function_is_reexecuted_without_regeneration(tmp_path, provisional):
    sc, graph = domain()
    fn = function()

    class ReuseClient:
        env, protocol = {}, 'fake'

        def complete(self, prompt, payload):
            assert payload['output_schema']['title'] == 'ReusePlan', 'No Composer call when existing F covers the task'
            assert payload['functions'][0]['id'] == fn['id']
            return json.dumps({'calls': [{'task': 1, 'function_id': fn['id']}], 'uncovered': []}), {}, 'stop'

    lib, records = compose(ReuseClient(), 'Compose.', {'tasks': [{'task': 1, 'question': 'Which regions?'}]},
        sc, graph, [] if provisional else [fn], {'text': 'Teams'}, tmp_path, lambda _: 'Which regions?',
        candidate_functions=[fn] if provisional else [])
    assert lib == [fn] and records[0]['reused_definition'] and records[0]['status'] == 'passed'
    report = json.loads((tmp_path/'catalog_validation.json').read_text(encoding='utf-8'))
    assert report['rounds'] == [] and report['complete_task_tests'] == [1]
    assert report['reuse']['covered_tasks'] == [1]


def test_current_schema_incompatibility_is_reported_before_reuse(tmp_path):
    from fibo_hybridqa.function_composer_v6 import reuse_first
    sc, graph = domain()
    bad = function()
    bad['schema_dependencies'].append('MissingProperty')

    class Client:
        def complete(self, *a):
            pytest.fail('An incompatible tool must not reach selection or execution')

    active, report = reuse_first(Client(), [{'task': 1, 'question': 'Regions?'}], sc, graph, [], [bad],
        {'text': 'Teams'}, {1: {'conditions': [], 'unsupported_reason': None}}, tmp_path, lambda _: 'Regions?')
    assert active == [] and report['candidate_incompatible']
    assert bad['schema_dependencies'][-1] == 'MissingProperty'


def test_new_revision_cannot_replace_a_successful_reused_output(tmp_path):
    sc, graph = domain()
    fn = function()
    changed = deepcopy(fn)
    changed['steps'][-1] = {'id': 'values', 'operator': 'select_ids', 'arguments': {'items': {'$step': 'teams'}}}

    class Client:
        env, protocol = {}, 'fake'

        def complete(self, prompt, payload):
            if payload['output_schema']['title'] == 'ReusePlan':
                return json.dumps({'calls': [{'task': 1, 'function_id': fn['id']}], 'uncovered': [2]}), {}, 'stop'
            return json.dumps({'function_patch': {'upsert': [changed], 'rationale': 'Revision',
                'tests': [{'function_id': fn['id'], 'arguments': {}, 'purpose': 'Other task'}]},
                'test_tasks': [2], 'unsupported': []}), {}, 'stop'

    lib, _ = compose(Client(), 'Compose.', {'tasks': [{'task': i, 'question': 'Regions?'} for i in (1, 2)]},
        sc, graph, [fn], {'text': 'Teams'}, tmp_path, lambda _: 'Regions?', max_rounds=1)
    assert lib == [fn]
    report = json.loads((tmp_path/'catalog_validation.json').read_text(encoding='utf-8'))
    assert any('REUSE_REGRESSION' in e.get('error', '') for e in report['rounds'][0]['errors'])


def test_failed_reuse_is_preserved_but_does_not_block_a_new_matching_function(tmp_path):
    sc, graph = domain()
    sc['classes'].append({**deepcopy(sc['classes'][0]), 'id': 'SubTeam', 'parents': ['Team']})
    old = function('oldSubteamRegions')
    old['steps'][0]['arguments']['entity_types'] = ['SubTeam']
    old['schema_dependencies'].append('SubTeam')
    new = function('allTeamRegions')

    class Client:
        env, protocol = {}, 'fake'

        def complete(self, prompt, payload):
            if payload['output_schema']['title'] == 'ReusePlan':
                return json.dumps({'calls': [{'task': 1, 'function_id': old['id']}], 'uncovered': []}), {}, 'stop'
            return json.dumps({'function_patch': {'upsert': [new], 'rationale': 'Broader type pattern',
                'tests': [{'function_id': new['id'], 'arguments': {}, 'purpose': 'Regions', 'expectation': 'nonempty'}]},
                'test_tasks': [1], 'unsupported': []}), {}, 'stop'

    lib, records = compose(Client(), 'Compose.', {'tasks': [{'task': 1, 'question': 'Regions?'}]},
        sc, graph, [old], {'text': 'Teams'}, tmp_path, lambda _: 'Regions?', max_rounds=1)
    assert {f['id'] for f in lib} == {old['id'], new['id']}
    assert any(r['status'] == 'failed' and r.get('reused_definition') for r in records)
    report = json.loads((tmp_path/'catalog_validation.json').read_text(encoding='utf-8'))
    assert report['complete_task_tests'] == [1]


def test_a_later_failed_test_of_the_retained_version_is_not_hidden(tmp_path):
    class Regressing(Client):
        def complete(self, prompt, payload):
            if not self.calls:
                return super().complete(prompt, payload)
            self.calls.append(payload)
            return json.dumps({'function_patch': {'upsert': [], 'rationale': 'Reuse', 'tests': [
                {'function_id': 'readRegions', 'arguments': {'unknown': 1}, 'purpose': 'New probe'}]},
                'test_tasks': [1], 'unsupported': []}), {}, 'stop'
    sc, graph = domain()
    library, tests = compose(Regressing(), 'Compose.', {'tasks': [{'task': 1, 'question': 'Regions?'}]},
        sc, graph, [], {'text': 'Teams'}, tmp_path, lambda _: 'Regions?', max_rounds=2)
    assert [f['id'] for f in library] == ['readRegions']
    assert [t['status'] for t in tests] == ['passed', 'passed', 'failed']
    assert tests[1]['automatic_query_test'] and tests[1]['query_call_verified']
    report = json.loads((tmp_path/'catalog_validation.json').read_text(encoding='utf-8'))
    assert report['blocking_tasks'] == [1]


@pytest.mark.parametrize('declare_slot', [False, True])
def test_direct_fixture_cannot_hide_missing_runtime_slot_in_complete_task_test(tmp_path, declare_slot):
    class QueryClient:
        env, protocol = {}, 'test'

        def complete(self, prompt, payload):
            if 'slot_specs' in payload:
                return json.dumps({'slots': {'region': {'value': 'Southern Europe',
                    'evidence': 'Southern Europe', 'basis': 'explicit'}}}), {}, 'stop'
            fn = function('regionsByQuery')
            fn['parameters'] = [{'name': 'region', 'kind': 'string', 'description': 'Requested region'}]
            if declare_slot:
                fn['parameters'][0]['slot'] = {'type': 'string', 'description': 'Explicit requested region'}
            fn['steps'].insert(1, {'id': 'filtered', 'operator': 'filter_categorical', 'arguments': {
                'entities': {'$step': 'teams'}, 'conditions': [{'field': 'region', 'values': [{'$param': 'region'}]}]}})
            fn['steps'][-1]['arguments']['items'] = {'$step': 'filtered'}
            return json.dumps({'function_patch': {'upsert': [fn], 'tests': [
                {'function_id': fn['id'], 'arguments': {'region': 'Southern Europe'},
                 'purpose': 'Direct execution fixture', 'expectation': 'nonempty'}], 'rationale': 'Domain filter'},
                'test_tasks': [1], 'unsupported': []}), {}, 'stop'

    sc, graph = domain()
    question = 'Which regions are in Southern Europe?'
    library, _ = compose(QueryClient(), '', {'tasks': [{'task': 1, 'question': question}]},
        sc, graph, [], {'text': 'Teams'}, tmp_path, lambda _: question, max_rounds=1)
    report = json.loads((tmp_path/'catalog_validation.json').read_text())
    receipts = report['rounds'][0]['execution_tests']
    assert receipts[0]['status'] == 'passed' and receipts[0]['binding_mode'] == 'explicit_fixture'
    assert receipts[1]['automatic_query_test']
    assert (receipts[1]['status'] == 'passed') == declare_slot
    assert report['complete_task_tests'] == ([1] if declare_slot else [])
    assert bool(library) == declare_slot
    if not declare_slot:
        assert receipts[1]['error_code'] == 'ARGUMENT_SOURCE'


def test_domain_candidate_function_applies_all_hotel_constraints_in_one_call():
    from fibo_hybridqa import schema_policy_v6 as policy
    ev = [{'source_id': 'hotels', 'quote': 'Hotel records'}]
    element = {'label': 'Hotel', 'description': 'Hotel records', 'evidence': ev}
    sc = policy.Schema.model_validate({'classes': [{'id': 'Hotel', **element}], 'data_properties': [
        {'id': name, 'domain': 'Hotel', 'datatype': dtype, 'semantic_role': name, **element}
        for name, dtype in [('price', 'decimal'), ('room', 'string'), ('occupancy', 'integer'),
                            ('minimumStay', 'integer')]]}).model_dump()
    graph = {'entities': [], 'object_facts': [], 'data_facts': [], 'issues': []}
    rows = []
    for i, properties in enumerate([
        {'price': 90, 'room': 'double', 'occupancy': 2, 'minimumStay': 2},
        {'price': 80, 'room': 'double', 'occupancy': 1, 'minimumStay': 2},
        {'price': 70, 'room': 'double', 'occupancy': 4, 'minimumStay': 5},
        {'price': 60, 'room': 'single', 'occupancy': 4, 'minimumStay': 1},
        {'price': 150, 'room': 'double', 'occupancy': 4, 'minimumStay': 1}]):
        eid = f'h{i}'
        graph['entities'].append({'id': eid, 'class_id': 'Hotel', 'label': eid, 'evidence': ev})
        support = []
        for field, value in properties.items():
            fid = eid+'_'+field
            support.append(fid)
            graph['data_facts'].append({'id': fid, 'subject': eid, 'predicate': field,
                                        'value': value, 'unit': None, 'evidence': ev})
        rows.append({'id': eid, 'type': 'Hotel', 'properties': properties, '_support_ids': support})
    params = [{'name': 'hotels', 'kind': 'entity_records', 'class_id': 'Hotel', 'description': 'Observed hotels'}]
    params += [{'name': n, 'kind': kind, 'description': n} for n, kind in
               [('budget', 'number'), ('people', 'number'), ('nights', 'number'), ('roomType', 'string')]]
    steps = []
    previous = {'$param': 'hotels'}
    for sid, op, condition in [
        ('affordable', 'filter_numeric', {'field': 'price', 'maximum': {'$param': 'budget'}}),
        ('roomMatch', 'filter_categorical', {'field': 'room', 'values': [{'$param': 'roomType'}]}),
        ('enoughBeds', 'filter_numeric', {'field': 'occupancy', 'minimum': {'$param': 'people'}}),
        ('stayAllowed', 'filter_numeric', {'field': 'minimumStay', 'maximum': {'$param': 'nights'}})]:
        steps.append({'id': sid, 'operator': op, 'arguments': {'entities': previous, 'conditions': [condition]}})
        previous = {'$step': sid}
    steps.append({'id': 'candidates', 'operator': 'select_ids', 'arguments': {'items': previous}})
    fn = {'id': 'accommodationCandidates', 'label': 'Accommodation candidates', 'description': 'Apply all constraints.',
          'parameters': params, 'steps': steps, 'output_step': 'candidates', 'output_kind': 'list',
          'answer_ready': False, 'schema_dependencies': ['Hotel', 'price', 'room', 'occupancy', 'minimumStay'],
          'evidence': ev}
    compiled, _ = compile_function(fn, sc)
    args = {'hotels': rows, 'budget': 100, 'people': 2, 'nights': 3, 'roomType': 'double'}
    result = run_function(compiled, args, sc, graph)
    assert result['value'] == ['h0']
    assert len(result['trace']) == 5 and result['fact_ids']
