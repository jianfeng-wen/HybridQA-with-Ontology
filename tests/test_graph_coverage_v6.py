import json
from copy import deepcopy

import pytest

from fibo_hybridqa import graph_coverage_v6 as coverage
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.segmented_graph_v6 import build_whole


def sample():
    text = 'An inspection of Bay One recorded 42 units.'
    evidence = [{'source_id': 'p', 'quote': text}]
    source = {'context_id': 'generic', 'table': {'cells': []}, 'paragraphs': [{'id': 'p', 'text': text}]}
    def element(identifier, **fields):
        return {'id': identifier, 'label': identifier, 'description': identifier, 'evidence': evidence, **fields}
    schema = s.Schema.model_validate({'classes': [element(c) for c in ('Facility', 'Inspection', 'Unused')],
        'object_properties': [element('inspectedFacility', domain='Inspection', range='Facility')],
        'data_properties': [element('facilityName', domain='Facility', datatype='string'),
                            element('reading', domain='Inspection', datatype='integer')]}).model_dump()
    plan = {'classes': [
        {'class_id': 'Facility', 'status': 'supported', 'reason': 'Named in the source',
         'checks': [{'id': 'name', 'property_id': 'facilityName', 'value': 'Bay One', 'evidence': evidence}]},
        {'class_id': 'Inspection', 'status': 'supported', 'reason': 'Source states inspection and result',
         'checks': [{'id': 'reading', 'property_id': 'reading', 'value': '42', 'evidence': evidence},
                    {'id': 'owner', 'property_id': 'inspectedFacility', 'value': None, 'evidence': evidence}]},
        {'class_id': 'Unused', 'status': 'no_source_evidence', 'reason': 'No supporting assertion', 'checks': []}]}
    graph = {'entities': [{'id': 'site', 'class_id': 'Facility', 'label': 'Bay One', 'evidence': evidence},
                          {'id': 'inspection', 'class_id': 'Inspection', 'label': 'Inspection', 'evidence': evidence}],
        'object_facts': [{'id': 'owner', 'subject': 'inspection', 'predicate': 'inspectedFacility',
                          'object': 'site', 'evidence': evidence}],
        'data_facts': [{'id': 'name', 'subject': 'site', 'predicate': 'facilityName', 'value': 'Bay One', 'evidence': evidence},
                       {'id': 'reading', 'subject': 'inspection', 'predicate': 'reading', 'value': '42',
                        'unit': {'kind': 'count', 'unit': 'count', 'multiplier': '1', 'evidence': evidence},
                        'evidence': evidence}],
        'issues': []}
    return tuple(deepcopy(value) for value in (source, schema, plan, graph))


def test_plan_and_graph_keep_unsupported_classes_empty_without_failure():
    source, schema, plan, graph = sample()
    checked = coverage.validate_plan(plan, schema, source)
    result = coverage.assess(checked, graph, schema)
    assert result['passed'] and result['check_count'] == 3
    assert not result['semantic_completeness_verified']
    assert not any(e['class_id'] == 'Unused' for e in graph['entities'])


@pytest.mark.parametrize('mutation', ['unknown_class', 'unknown_property', 'wrong_domain',
                                    'fake_quote', 'fake_value', 'number_substring', 'duplicate_id', 'missing_class'])
def test_invalid_or_unwitnessed_obligations_are_rejected(mutation):
    source, schema, plan, _ = sample()
    check = plan['classes'][1]['checks'][0]
    if mutation == 'unknown_class': plan['classes'][1]['class_id'] = 'Invented'
    elif mutation == 'unknown_property': check['property_id'] = 'invented'
    elif mutation == 'wrong_domain': check['property_id'] = 'facilityName'
    elif mutation == 'fake_quote': check['evidence'] = [{'source_id': 'p', 'quote': 'invented quote'}]
    elif mutation == 'fake_value': check['value'] = '900'
    elif mutation == 'number_substring': check['value'] = '4'
    elif mutation == 'duplicate_id': check['id'] = 'name'
    else: plan['classes'].pop()
    with pytest.raises(ValueError):
        coverage.validate_plan(plan, schema, source)


def test_existing_labels_and_paragraph_citations_do_not_hide_missing_properties():
    _, schema, plan, graph = sample()
    graph['object_facts'] = []
    graph['data_facts'] = graph['data_facts'][:1]
    result = coverage.assess(plan, graph, schema)
    assert not result['passed']
    assert {i['check_id'] for i in result['issues']} == {'reading', 'owner'}


def test_wrong_value_or_other_source_does_not_satisfy_witness():
    _, schema, plan, graph = sample()
    graph['data_facts'][1]['value'] = '41'
    assert not coverage.assess(plan, graph, schema)['passed']
    graph['data_facts'][1]['value'] = '42'
    graph['data_facts'][1]['evidence'][0]['source_id'] = 'other'
    assert not coverage.assess(plan, graph, schema)['passed']


def test_inherited_properties_and_numeric_commas_are_supported():
    source, schema, plan, graph = sample()
    schema['classes'].append({**deepcopy(schema['classes'][1]), 'id': 'SpecialInspection', 'parents': ['Inspection']})
    graph['entities'][1]['class_id'] = 'SpecialInspection'
    graph['data_facts'][1]['value'] = '1,250'
    for group in ('entities', 'object_facts', 'data_facts'):
        for item in graph[group]:
            for ev in item['evidence']: ev['quote'] = ev['quote'].replace('42', '1,250')
    for item in (source['paragraphs'][0],): item['text'] = item['text'].replace('42', '1,250')
    for review in plan['classes']:
        for check in review['checks']: check['evidence'][0]['quote'] = source['paragraphs'][0]['text']
    plan['classes'][1]['checks'][0]['value'] = '1250'
    plan['classes'].append({'class_id': 'SpecialInspection', 'status': 'no_source_evidence',
                            'reason': 'No distinct subclass stated', 'checks': []})
    assert coverage.validate_plan(plan, schema, source)
    assert coverage.assess(plan, graph, schema)['passed']


def test_missing_entire_record_is_repaired_with_fixed_schema_and_full_source(tmp_path):
    source, schema, plan, graph = sample()
    incomplete = deepcopy(graph)
    incomplete['entities'] = incomplete['entities'][:1]
    incomplete['object_facts'] = []
    incomplete['data_facts'] = incomplete['data_facts'][:1]
    calls = []
    class Client:
        env, protocol = {}, 'test'
        def complete(self, prompt, payload):
            assert payload['source'] == source and payload['schema'] == schema
            assert not {'question', 'gold', 'reference', 'answer'} & payload.keys()
            if payload['output_schema']['title'] == 'ExtractionCoveragePlan':
                return json.dumps(plan), {}, 'stop'
            calls.append(payload)
            if len(calls) == 2:
                feedback = payload['validation_feedback']
                assert feedback['error_counts']['source_supported_fact_missing'] == 2
                assert {f['check_id'] for f in feedback['missing_facts']} == {'reading', 'owner'}
                assert payload['previous_invalid_response']
            return json.dumps(incomplete if len(calls) == 1 else graph), {}, 'stop'
    accepted, _ = build_whole(Client(), '', {'schema': schema}, schema, source, {}, tmp_path,
        s.InstanceGraph, lambda raw, src, sc, _: s.check_graph(raw, sc, s.source_material(src)))
    assert len(calls) == 2 and accepted['source_schema_coverage']['passed']
    assert accepted['whole_source_extraction']['validation_count'] == 2
    assert not accepted['whole_source_extraction']['automatic_splitting']


def test_metadata_reference_is_grounded_only_in_its_cited_source_unit():
    source, schema, plan, _ = sample()
    schema['data_properties'].append({**schema['data_properties'][0], 'id': 'facilityReference'})
    plan['classes'][0]['checks'][0]['property_id'] = 'facilityReference'
    source['paragraphs'][0]['wiki_id'] = '/reference/facility_7'
    plan['classes'][0]['checks'][0]['value'] = '/reference/facility_7'
    checked = coverage.validate_plan(plan, schema, source)
    assert checked['classes'][0]['checks'][0]['value_basis'] == 'source_metadata'
    source['paragraphs'][0].pop('wiki_id')
    source['paragraphs'].append({'id': 'other', 'text': 'Other site', 'wiki_id': '/reference/facility_7'})
    with pytest.raises(coverage.CoveragePlanError) as caught:
        coverage.validate_plan(plan, schema, source)
    assert caught.value.feedback['errors'][0]['check_id'] == 'name'
    assert caught.value.feedback['errors'][0]['property_id'] == 'facilityReference'


def test_punctuation_spacing_in_a_source_written_value_is_not_an_omission():
    source, schema, plan, _ = sample()
    text = 'An inspection of Bay , One recorded 42 units.'
    source['paragraphs'][0]['text'] = text
    for review in plan['classes']:
        for check in review['checks']:
            check['evidence'] = [{'source_id': 'p', 'quote': text}]
    plan['classes'][0]['checks'][0]['value'] = 'Bay, One'
    assert coverage.validate_plan(plan, schema, source)
    assert coverage.normalized('June 2, 2020') == coverage.normalized('June 2 , 2020')


def test_object_source_mentions_are_context_not_literal_entity_ids():
    source, schema, plan, graph = sample()
    plan['classes'][1]['checks'][1]['value'] = 'Bay One'
    checked = coverage.validate_plan(plan, schema, source)
    result = coverage.assess(checked, graph, schema)
    assert result['passed'] and result['checks'][-1]['match_kind'] == 'source_scoped_relation'
    assert graph['object_facts'][0]['object'] == 'site'
    plan['classes'][1]['checks'][1]['value'] = 'invented_entity_id'
    with pytest.raises(coverage.CoveragePlanError):
        coverage.validate_plan(plan, schema, source)


def test_plan_feedback_lists_each_bad_check_instead_of_one_generic_failure():
    source, schema, plan, _ = sample()
    plan['classes'][0]['checks'][0]['value'] = 'Never listed'
    plan['classes'][1]['checks'][0]['value'] = '999'
    with pytest.raises(coverage.CoveragePlanError) as caught:
        coverage.validate_plan(plan, schema, source)
    assert {e['check_id'] for e in caught.value.feedback['errors']} == {'name', 'reading'}
