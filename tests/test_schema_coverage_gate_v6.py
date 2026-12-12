"""Test-time coverage gate: block only unrealizable required needs."""
import pytest

from fibo_hybridqa.schema_coverage_gate_v6 import (decide, gap_feedback, instance_gaps,
                                                  need_view, schema_catalog, summary)


def world():
    schema = {'classes': [{'id': 'Town', 'label': 'town', 'parents': []},
                          {'id': 'Country', 'label': 'country', 'parents': []}],
              'object_properties': [{'id': 'townCountry', 'label': 'country',
                                     'domain': 'Town', 'range': 'Country'}],
              'data_properties': [{'id': 'townName', 'label': 'name', 'domain': 'Town',
                                   'datatype': 'string', 'description': 'name of the town'},
                                  {'id': 'townProvince', 'label': 'province', 'domain': 'Town',
                                   'datatype': 'string', 'description': 'province'}],
              'constraints': []}
    requirements = {'task_scope': 'town province', 'answer_kind': 'text', 'reasoning_pattern': 'lookup',
                    'needs': [
                        {'id': 'n1', 'kind': 'entity', 'description': 'the town', 'required': True,
                         'evidence': [{'source_id': 'p1', 'quote': 'Kapan'}]},
                        {'id': 'n2', 'kind': 'attribute', 'description': 'town province',
                         'required': True,
                         'evidence': [{'source_id': 'p1', 'quote': 'Syunik Province'}]},
                        {'id': 'n3', 'kind': 'relation', 'description': 'country of the town',
                         'required': False,
                         'evidence': [{'source_id': 'p1', 'quote': 'Armenia'}]}]}
    return schema, requirements


def coverage(statuses):
    rows = []
    for need_id, (status, ids, reason) in statuses.items():
        rows.append({'requirement_id': need_id, 'status': status, 'schema_ids': ids, 'reason': reason})
    return rows


def test_required_unrealizable_need_blocks():
    schema, requirements = world()
    entries = coverage({'n1': ('covered', ['Town'], 'entity class'),
                        'n2': ('unsupported', [], 'no province attribute in the Schema'),
                        'n3': ('covered', ['townCountry'], 'relation present')})
    decision = decide(requirements, schema, entries)
    assert decision['blocked'] and [c['requirement_id'] for c in decision['hard_gaps']] == ['n2']
    assert not decision['all_required_covered']
    assert 'n2' in gap_feedback(requirements, decision)
    assert 'no province attribute' in gap_feedback(requirements, decision)


def test_optional_or_alternative_need_does_not_block():
    schema, requirements = world()
    entries = coverage({'n1': ('covered', ['Town'], 'entity class'),
                        'n2': ('covered', ['townProvince'], 'literal attribute'),
                        'n3': ('unsupported', [], 'country relation not modeled')})
    decision = decide(requirements, schema, entries)
    assert not decision['blocked'] and decision['hard_gaps'] == []
    # A required relation carried by a literal attribute is a soft, recorded alternative.
    requirements['needs'][2]['required'] = True
    entries = coverage({'n1': ('covered', ['Town'], 'entity class'),
                        'n2': ('covered', ['townProvince'], 'literal attribute'),
                        'n3': ('covered', ['townProvince'], 'country carried as a literal')})
    decision = decide(requirements, schema, entries)
    assert [c['requirement_id'] for c in decision['soft_gaps']] == ['n3']
    assert not decision['blocked'] and not decision['all_required_covered']


def test_coverage_must_declare_every_need_once():
    schema, requirements = world()
    with pytest.raises(ValueError):
        decide(requirements, schema, coverage({'n1': ('covered', ['Town'], 'entity class')}))


def test_instance_gap_only_when_every_mapped_element_is_empty():
    schema, requirements = world()
    graph = {'entities': [{'id': 't1', 'class_id': 'Town'}],
             'object_facts': [],
             'data_facts': [{'id': 'd1', 'subject': 't1', 'predicate': 'townName', 'value': 'Kapan'}]}
    entries = coverage({'n1': ('covered', ['Town'], 'entity class'),
                        'n2': ('covered', ['townProvince'], 'literal attribute'),
                        'n3': ('covered', ['townName'], 'name carries the town')})
    decision = decide(requirements, schema, entries)
    gaps = instance_gaps(schema, graph, decision)
    assert [g['requirement_id'] for g in gaps] == ['n2']
    assert gaps[0]['instance_counts'] == {'townProvince': 0}
    graph['data_facts'].append({'id': 'd2', 'subject': 't1', 'predicate': 'townProvince',
                               'value': 'Syunik'})
    assert instance_gaps(schema, graph, decision) == []


def test_gate_summary_stops_before_build_or_answer():
    schema, requirements = world()
    blocked = decide(requirements, schema, coverage({
        'n1': ('covered', ['Town'], 'entity class'),
        'n2': ('unsupported', [], 'missing'), 'n3': ('covered', ['townCountry'], 'relation')}))
    stopped = summary(blocked, [])
    assert stopped['stopped_before_build'] and stopped['stopped_before_answer']
    assert stopped['schema_hard_gaps'] == ['n2']
    soft = decide(requirements, schema, coverage({
        'n1': ('covered', ['Town'], 'entity class'),
        'n2': ('covered', ['townProvince'], 'literal'),
        'n3': ('covered', ['townProvince'], 'literal')}))
    assert not summary(soft, [])['stopped_before_build']


def test_payload_views_stay_compact_and_evidence_only():
    schema, requirements = world()
    catalog = schema_catalog(schema)
    assert set(catalog) == {'classes', 'object_properties', 'data_properties'}
    assert catalog['data_properties'][0]['id'] == 'townName'
    needs = need_view(requirements)
    assert needs[1]['quotes'] == ['Syunik Province'] and 'evidence' not in needs[1]
