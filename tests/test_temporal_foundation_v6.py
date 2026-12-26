"""Small source-backed temporal examples; no API, datasets or historical scores."""
import json
from copy import deepcopy

import pytest

from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import temporal_foundation_v6 as t
from fibo_hybridqa.graph_quality_v6 import assess_graph_quality
from fibo_hybridqa.temporal_profile_v6 import audit as format_audit


def example(kind='interval', value='2015-03', precision='month', modifier='START'):
    texts = {
        'interval': 'Venue A used East Park from August 2013 until early March 2015.',
        'point': 'Venue A adopted East Park in '+value+'.',
        'open': 'Venue A has used East Park since August 2013.',
        'none': 'Venue A uses the name East Park.',
        'status': 'Venue A is currently known as East Park.',
        'unresolved': 'Venue A adopted East Park around the turn of the century.',
    }
    material = {'p': texts[kind], 'other': 'Company B hired Person C in 2019.'}
    ev = [{'source_id': 'p', 'quote': material['p']}]

    def element(identifier, **fields):
        return dict(id=identifier, label=identifier, description=identifier, evidence=deepcopy(ev), **fields)

    schema = t.seed()
    schema['classes'] += [element('Venue'), element('NameUsage', parents=[t.RECORD])]
    schema['object_properties'] += [element('namedSubject', domain='NameUsage', range='Venue', semantic_role='named subject')]
    schema['data_properties'] += [element('nameText', domain='NameUsage', datatype='string', semantic_role='name text')]
    schema = policy.check_schema(schema, material)
    graph = {'entities': [], 'object_facts': [], 'data_facts': [], 'issues': []}

    def node(identifier, cls):
        graph['entities'].append({'id': identifier, 'class_id': cls, 'label': identifier, 'evidence': deepcopy(ev)})

    def edge(subject, predicate, target):
        graph['object_facts'].append({'id': 'o'+str(len(graph['object_facts'])), 'subject': subject,
                                     'predicate': predicate, 'object': target, 'evidence': deepcopy(ev)})

    def fact(subject, predicate, literal):
        graph['data_facts'].append({'id': 'd'+str(len(graph['data_facts'])), 'subject': subject,
                                   'predicate': predicate, 'value': literal, 'evidence': deepcopy(ev)})

    def position(identifier, raw, normalized=None, grain=None, mod='NONE'):
        node(identifier, t.POSITION)
        fact(identifier, t.RAW, raw)
        if normalized is not None:
            fact(identifier, t.VALUE, normalized)
            fact(identifier, t.PRECISION, grain)
        fact(identifier, t.MODIFIER, mod)

    node('venue', 'Venue')
    node('usage', 'NameUsage')
    edge('usage', 'namedSubject', 'venue')
    fact('usage', 'nameText', 'East Park')
    if kind in ('interval', 'open'):
        node('period', t.INTERVAL)
        edge('usage', t.DURING, 'period')
        position('begin', 'August 2013', '2013-08', 'month')
        edge('period', t.BEGIN, 'begin')
        if kind == 'interval':
            position('end', 'early March 2015', value, precision, modifier)
            edge('period', t.END, 'end')
        fact('usage', t.TEXT, 'August 2013 until early March 2015' if kind == 'interval' else 'August 2013')
    elif kind in ('point', 'unresolved'):
        raw = value if kind == 'point' else 'around the turn of the century'
        position('time', raw, value if kind == 'point' else None, precision, modifier)
        edge('usage', t.AT, 'time')
        fact('usage', t.TEXT, raw)
    elif kind == 'status':
        fact('usage', t.STATUS, 'current_at_source')
    return schema, graph, material


def codes(report):
    return {e['code'] for e in report['errors']}


def role_example():
    schema, graph, material = example('none')
    material['p'] = ('Venue A opened in April 2010. In May 2025 East Park was proposed for July 2025; '
                     'in June 2025 the proposal was replaced with August 2025.')
    ev = [{'source_id': 'p', 'quote': material['p']}]
    for group in ('classes', 'object_properties', 'data_properties'):
        for item in schema[group]:
            if not item['id'].startswith(t.PREFIX):
                item['evidence'] = deepcopy(ev)
    for group in ('entities', 'object_facts', 'data_facts'):
        for item in graph[group]:
            item['evidence'] = deepcopy(ev)
    for pid, owner, role in [('openedAt', 'Venue', 'opening'), ('proposedUseAt', 'NameUsage', 'planned_use'),
                             ('decidedAt', 'NameUsage', 'decision')]:
        schema['object_properties'].append({'id': pid, 'label': pid, 'description': role,
            'domain': owner, 'range': t.POSITION, 'semantic_role': t.ROLE_PREFIX+role, 'evidence': deepcopy(ev)})
    schema['object_properties'].append({'id': 'replaces', 'label': 'Replaces', 'description': 'Replaces a proposal',
        'domain': 'NameUsage', 'range': 'NameUsage', 'semantic_role': 'supersedes', 'evidence': deepcopy(ev)})
    schema = policy.check_schema(schema, material)

    def edge(subject, predicate, target):
        graph['object_facts'].append({'id': 'role'+str(len(graph['object_facts'])), 'subject': subject,
            'predicate': predicate, 'object': target, 'evidence': deepcopy(ev)})

    def position(owner, pid, raw, normalized):
        identifier = owner+'_'+pid
        graph['entities'].append({'id': identifier, 'class_id': t.POSITION, 'label': raw, 'evidence': deepcopy(ev)})
        edge(owner, pid, identifier)
        for prop, value in [(t.RAW, raw), (t.VALUE, normalized), (t.PRECISION, 'month'), (t.MODIFIER, 'NONE')]:
            graph['data_facts'].append({'id': 'roledata'+str(len(graph['data_facts'])), 'subject': identifier,
                'predicate': prop, 'value': value, 'evidence': deepcopy(ev)})

    graph['entities'].append({'id': 'usage2', 'class_id': 'NameUsage', 'label': 'Revised proposal', 'evidence': deepcopy(ev)})
    edge('usage2', 'namedSubject', 'venue')
    edge('usage2', 'replaces', 'usage')
    position('venue', 'openedAt', 'April 2010', '2010-04')
    position('usage', 'proposedUseAt', 'July 2025', '2025-07')
    position('usage', 'decidedAt', 'May 2025', '2025-05')
    position('usage2', 'proposedUseAt', 'August 2025', '2025-08')
    position('usage2', 'decidedAt', 'June 2025', '2025-06')
    return schema, graph, material


def test_intrinsic_entity_time_and_multiple_version_roles_are_distinct():
    schema, graph, material = role_example()
    s.check_graph(graph, schema, material)
    report = t.audit(schema, graph, material)
    assert report['passed'] and report['position_count'] == 5
    # Decision and planned use are NOT the beginning/end of a validity interval.
    assert report['interval_count'] == 0 and report['record_count'] == 2
    assert not report['semantics_verified']


def test_one_need_can_bind_multiple_owned_roles_and_an_entity_date():
    schema, _, _ = role_example()
    bindings = [{'requirement_id': 'T', 'class_id': owner, 'kind': 'point', 'property_id': pid}
                for owner, pid in [('Venue', 'openedAt'), ('NameUsage', 'proposedUseAt'), ('NameUsage', 'decidedAt')]]
    assert t.require_integration(schema, bindings, {'needs': [{'id': 'T', 'temporal': True}]},
        [{'requirement_id': 'T', 'status': 'covered'}])['passed']
    with pytest.raises(ValueError, match='Duplicate'):
        t.require_integration(schema, bindings+bindings[:1])


@pytest.mark.parametrize('change', ['unnamed', 'invalid_role', 'business_range', 'system_owner'])
def test_domain_time_roles_cannot_bypass_the_shared_value_interface(change):
    schema, _, material = role_example()
    prop = next(p for p in schema['object_properties'] if p['id'] == 'decidedAt')
    prop.update({'unnamed': {'semantic_role': 'date'},
                 'invalid_role': {'semantic_role': t.ROLE_PREFIX+'Decision Time'},
                 'business_range': {'range': 'Venue'},
                 'system_owner': {'domain': t.POSITION}}[change])
    with pytest.raises(ValueError, match='Temporal|temporal|Reuse validAt'):
        policy.check_schema(schema, material)


@pytest.mark.parametrize('change', ['wrong_owner', 'wrong_kind', 'missing_role'])
def test_role_binding_cannot_fall_back_to_an_unrelated_time(change):
    schema, _, _ = role_example()
    binding = {'requirement_id': 'T', 'class_id': 'NameUsage', 'kind': 'point', 'property_id': 'decidedAt'}
    binding.update({'wrong_owner': {'class_id': 'Venue'}, 'wrong_kind': {'kind': 'interval'},
                    'missing_role': {'property_id': 'absent'}}[change])
    with pytest.raises(ValueError, match='owned temporal role'):
        t.require_integration(schema, [binding])


@pytest.mark.parametrize('change', ['orphan', 'wrong_owner', 'wrong_range', 'source', 'quarantine'])
def test_role_graph_rejects_structural_and_provenance_errors(change):
    schema, graph, material = role_example()
    edge = next(f for f in graph['object_facts'] if f['predicate'] == 'decidedAt')
    expected = {'orphan': 'orphan_temporal_position',
                'wrong_owner': 'temporal_role_owner', 'wrong_range': 'temporal_endpoint_type',
                'source': 'temporal_provenance_mismatch', 'quarantine': 'quarantined_temporal_material'}[change]
    if change == 'orphan':
        graph['object_facts'].remove(edge)
    elif change == 'wrong_owner':
        edge['subject'] = 'venue'
    elif change == 'wrong_range':
        edge['object'] = 'venue'
    elif change == 'source':
        edge['evidence'] = [{'source_id': 'other', 'quote': material['other']}]
    else:
        graph['quarantined'] = [{'item': deepcopy(edge)}]
    assert expected in codes(t.audit(schema, graph, material))


def test_named_interval_role_reuses_boundary_validation():
    schema, graph, material = example()
    old = next(p for p in schema['object_properties'] if p['id'] == t.DURING)
    schema['object_properties'].append({**deepcopy(old), 'id': 'licensedPeriod', 'domain': 'Venue',
        'origin': 'explicit', 'semantic_role': t.ROLE_PREFIX+'licensed_period',
        'evidence': [{'source_id': 'p', 'quote': material['p']}]})
    next(f for f in graph['object_facts'] if f['predicate'] == t.DURING).update(subject='venue', predicate='licensedPeriod')
    graph['data_facts'] = [f for f in graph['data_facts'] if f['predicate'] != t.TEXT]
    schema = policy.check_schema(schema, material)
    assert t.audit(schema, graph, material)['passed']


def multi_period_example(named=True):
    schema, graph, material = example()
    material['p'] += ' Venue A used East Park again from 2018 until 2020.'
    ev = [{'source_id': 'p', 'quote': material['p']}]
    for group in ('entities', 'object_facts', 'data_facts'):
        for item in graph[group]:
            item['evidence'] = deepcopy(ev)
    graph['data_facts'] = [f for f in graph['data_facts'] if f['predicate'] != t.TEXT]
    predicate = 'usagePeriods' if named else t.DURING
    if named:
        schema['object_properties'].append({'id': predicate, 'label': predicate, 'description': 'Stated use periods',
            'domain': 'NameUsage', 'range': t.INTERVAL, 'semantic_role': t.ROLE_PREFIX+'usage_periods', 'evidence': ev})
        next(f for f in graph['object_facts'] if f['predicate'] == t.DURING)['predicate'] = predicate
    graph['entities'] += [{'id': eid, 'class_id': cls, 'label': eid, 'evidence': deepcopy(ev)}
                          for eid, cls in [('period2', t.INTERVAL), ('begin2', t.POSITION), ('end2', t.POSITION)]]
    graph['object_facts'] += [{'id': 'extra_'+str(i), 'subject': subject, 'predicate': pred, 'object': obj, 'evidence': deepcopy(ev)}
                             for i, (subject, pred, obj) in enumerate([
                                 ('usage', predicate, 'period2'), ('period2', t.BEGIN, 'begin2'), ('period2', t.END, 'end2')])]
    for owner, year in [('begin2', '2018'), ('end2', '2020')]:
        graph['data_facts'] += [{'id': owner+str(i), 'subject': owner, 'predicate': pid, 'value': value, 'evidence': deepcopy(ev)}
                               for i, (pid, value) in enumerate([(t.RAW, year), (t.VALUE, year), (t.PRECISION, 'year'), (t.MODIFIER, 'NONE')])]
    return policy.check_schema(schema, material), graph, material, predicate


@pytest.mark.parametrize('named', [False, True])
def test_same_role_can_preserve_two_separate_intervals_without_schema_upper_bound(named):
    schema, graph, material, predicate = multi_period_example(named)
    s.check_graph(graph, schema, material)
    report = t.audit(schema, graph, material)
    assert report['passed'] and report['interval_count'] == 2
    assert report['explicit_temporal_upper_bound_count'] == 0
    assert {f['object'] for f in graph['object_facts'] if f['subject'] == 'usage' and f['predicate'] == predicate} == {'period', 'period2'}
    assert next(f['value'] for f in graph['data_facts'] if f['subject'] == 'end' and f['predicate'] == t.VALUE) == '2015-03'
    assert next(f['value'] for f in graph['data_facts'] if f['subject'] == 'begin2' and f['predicate'] == t.VALUE) == '2018'


@pytest.mark.parametrize('named', [False, True])
@pytest.mark.parametrize('kind,limit,passed', [('max_cardinality', 1, False), ('max_cardinality', 2, True),
                                            ('exact_cardinality', 1, False)])
def test_explicit_schema_time_upper_bounds_are_enforced_on_inherited_classes(named, kind, limit, passed):
    schema, graph, material, predicate = multi_period_example(named)
    parent = next(c for c in schema['classes'] if c['id'] == 'NameUsage')
    schema['classes'].append({**deepcopy(parent), 'id': 'SpecificUsage', 'parents': ['NameUsage']})
    next(e for e in graph['entities'] if e['id'] == 'usage')['class_id'] = 'SpecificUsage'
    schema['constraints'].append({'id': 'UsePeriodLimit', 'label': 'Use period limit', 'description': 'An explicitly modeled limit',
        'kind': kind, 'class_id': 'NameUsage', 'property_id': predicate, 'count': limit,
        'evidence': [{'source_id': 'p', 'quote': material['p']}]})
    schema = policy.check_schema(schema, material)
    report = t.audit(schema, graph, material)
    assert report['passed'] is passed
    if not passed:
        issue = next(e for e in report['errors'] if e['code'] == 'temporal_role_cardinality')
        assert issue['constraint_id'] == 'UsePeriodLimit' and issue['found_distinct_values'] == 2
        assert not assess_graph_quality(schema, graph)['passed']


@pytest.mark.parametrize('change,code', [('extra_endpoint', 'multiple_temporal_boundaries'),
                                      ('reversed', 'reversed_temporal_interval'),
                                      ('wrong_source', 'temporal_provenance_mismatch')])
def test_multiple_allowed_periods_still_require_valid_boundaries_and_evidence(change, code):
    schema, graph, material, _ = multi_period_example()
    if change == 'extra_endpoint':
        graph['object_facts'].append({'id': 'extra_begin', 'subject': 'period2', 'predicate': t.BEGIN, 'object': 'begin',
                                     'evidence': [{'source_id': 'p', 'quote': material['p']}]})
    elif change == 'reversed':
        next(f for f in graph['data_facts'] if f['subject'] == 'begin2' and f['predicate'] == t.VALUE)['value'] = '2021'
    else:
        next(f for f in graph['object_facts'] if f['object'] == 'period2')['evidence'] = [{'source_id': 'other', 'quote': material['other']}]
    assert code in codes(t.audit(schema, graph, material))


def test_table_time_evidence_uses_trusted_row_scope_and_survives_merge():
    from fibo_hybridqa.batch_graph_v6 import merge
    schema, graph, material = role_example()
    table = {'context_id': 'rows', 'table': {'header_rows': [0], 'cells': [
        {'id': 'header', 'row': 0}, {'id': 'subject', 'row': 1}, {'id': 'time', 'row': 1},
        {'id': 'other_time', 'row': 2}]}}
    material.update(subject='Venue A', time='April 2010', other_time='April 2010', header='Opening')
    ev_owner = [{'source_id': 'subject', 'quote': 'Venue A'}]
    ev_time = [{'source_id': 'time', 'quote': 'April 2010'}]
    next(e for e in graph['entities'] if e['id'] == 'venue')['evidence'] = ev_owner
    for fact in graph['data_facts']:
        if fact['subject'] == 'venue_openedAt':
            fact['evidence'] = deepcopy(ev_time)
    next(f for f in graph['object_facts'] if f['predicate'] == 'openedAt')['evidence'] = ev_owner + ev_time
    graph['temporal_source_groups'] = t.source_groups(table)
    assert 'header' not in graph['temporal_source_groups']
    assert t.audit(schema, graph, material)['passed']
    combined, _ = merge(schema, [graph], material, 'row-smoke')
    assert combined['temporal_source_groups'] == graph['temporal_source_groups']
    assert t.audit(schema, combined, material)['passed']
    for fact in graph['data_facts']:
        if fact['subject'] == 'venue_openedAt':
            fact['evidence'] = [{'source_id': 'other_time', 'quote': 'April 2010'}]
    assert 'temporal_provenance_mismatch' in codes(t.audit(schema, graph, material))


def test_asserted_edges_complete_only_exact_existing_time_and_record_evidence():
    schema, graph, material = role_example()
    material.update(date_cell='June 2025', record_cell='Latest proposal')
    record = next(e for e in graph['entities'] if e['id'] == 'usage2')
    record['evidence'] = [{'source_id': 'record_cell', 'quote': 'Latest proposal'}]
    raw = next(f for f in graph['data_facts'] if f['subject'] == 'usage2_decidedAt' and f['predicate'] == t.RAW)
    raw['evidence'] = [{'source_id': 'date_cell', 'quote': 'June 2025'}]
    assert not t.audit(schema, graph, material)['passed']
    original_values = [(f['subject'], f['predicate'], f.get('object', f.get('value')))
                       for kind in ('object_facts', 'data_facts') for f in graph[kind]]
    receipt = t.complete_evidence(schema, graph)
    assert receipt and t.audit(schema, graph, material)['passed']
    assert [(f['subject'], f['predicate'], f.get('object', f.get('value')))
            for kind in ('object_facts', 'data_facts') for f in graph[kind]] == original_values
    assert not t.complete_evidence(schema, graph)  # Idempotent; receipts describe actual additions.
    bad = deepcopy(graph)
    raw = next(f for f in bad['data_facts'] if f['subject'] == 'usage2_decidedAt' and f['predicate'] == t.RAW)
    raw['evidence'] = [{'source_id': 'date_cell', 'quote': 'June 2025'}]
    edge = next(f for f in bad['object_facts'] if f['subject'] == 'usage2' and f['predicate'] == 'decidedAt')
    edge['evidence'] = [{'source_id': 'other', 'quote': material['other']}]
    receipt = t.complete_evidence(schema, bad)
    assert not any(r['target_id'] == raw['id'] for r in receipt)
    assert 'temporal_provenance_mismatch' in codes(t.audit(schema, bad, material))


def test_entity_temporal_binding_feedback_names_requirement_and_owned_role():
    schema, _, _ = role_example()
    req = {'needs': [{'id': 'opening', 'temporal': True, 'description': 'Represent the opening date.'}]}
    binding = {'requirement_id': 'opening', 'class_id': 'Venue', 'kind': 'point', 'property_id': None}
    with pytest.raises(t.TemporalSchemaIntegrationError) as caught:
        t.require_integration(schema, [binding], req)
    detail = caught.value.feedback['binding_diagnostics'][0]
    assert detail['binding'] == binding and detail['requirement'] == 'Represent the opening date.'
    assert any(r['property_id'] == 'openedAt' for r in detail['owned_named_roles'])
    assert 'do not turn an ordinary entity' in detail['repair']
    binding['property_id'] = 'openedAt'
    assert t.require_integration(schema, [binding], req)['passed']


def test_schema_binding_structured_feedback_reaches_model_without_forcing_record_type(tmp_path):
    schema, _, _ = role_example()
    req = {'needs': [{'id': 'opening', 'temporal': True, 'description': 'Represent the opening date.'}]}

    class Client:
        env, protocol, calls = {}, 'fake', 0

        def complete(self, prompt, payload):
            self.calls += 1
            if self.calls > 1:
                assert payload['validation_feedback']['stage'] == 'temporal_schema_integration'
                assert payload['validation_feedback']['binding_diagnostics'][0]['binding']['class_id'] == 'Venue'
            return json.dumps({'requirement_id': 'opening', 'class_id': 'Venue', 'kind': 'point',
                'property_id': None if self.calls == 1 else 'openedAt'}), {}, 'stop'

    def validate(binding):
        t.require_integration(schema, [binding], req)
        return binding

    client = Client()
    result, _ = s.invoke(client, '', {}, t.TemporalBinding, validate, tmp_path)
    assert client.calls == 2 and result['property_id'] == 'openedAt'
    assert not s.subclass('Venue', t.RECORD, schema)


def test_modeling_design_checks_ownership_history_and_role_declarations():
    from fibo_hybridqa.requirements_v6 import check_modeling_design
    schema, _, _ = role_example()
    decisions = [
        {'class_id': 'Venue', 'kind': 'entity', 'grain': 'One venue', 'owned_properties': ['openedAt'],
         'temporal_roles': ['openedAt'], 'current_value_policy': 'derive_from_history',
         'identity_limitation': 'This structural fixture has no identity attribute'},
        {'class_id': 'NameUsage', 'kind': 'history', 'grain': 'One name proposal version',
         'owned_properties': ['nameText', 'namedSubject', 'proposedUseAt', 'decidedAt', 'replaces'],
         'history_owner_property': 'namedSubject', 'supersedes_property': 'replaces',
         'temporal_roles': ['proposedUseAt', 'decidedAt'], 'current_value_policy': 'not_applicable'}]
    report = check_modeling_design(schema, decisions, ['Venue', 'NameUsage'])
    assert report['passed'] and not report['normal_form_proven'] and not report['current_projection_executed']
    with pytest.raises(ValueError, match='cover each changed'):
        check_modeling_design(schema, decisions[:1], ['Venue', 'NameUsage'])
    for field, value, match in [('owned_properties', ['nameText'], 'owned business'),
                                ('temporal_roles', ['proposedUseAt'], 'Temporal role'),
                                ('history_owner_property', 'replaces', 'business owner'),
                                ('supersedes_property', 'namedSubject', 'compatible history')]:
        bad = deepcopy(decisions)
        bad[1][field] = value
        with pytest.raises(ValueError, match=match):
            check_modeling_design(schema, bad)


def test_system_module_is_source_independent_and_versioned():
    material = {}
    schema = policy.check_schema(t.seed(), material)
    assert material == {}  # The trusted Schema document never leaks into corpus material.
    assert schema == t.seed()
    assert all(e['origin'] == 'system_definition' for values in schema.values() for e in values)
    assert t.manifest()['sha256'] == s.digest(schema)
    first = t.seed()
    first['classes'][0]['label'] = 'changed'
    assert first != t.seed()


@pytest.mark.parametrize('mutation', ['datatype', 'remove', 'all', 'reserved'])
def test_models_cannot_mutate_or_remove_the_foundation(mutation):
    schema = t.seed()
    patch = {'rationale': 'An invalid domain proposal'}
    if mutation == 'datatype':
        changed = deepcopy(schema['data_properties'][0])
        changed['datatype'] = 'date'
        patch['data_properties_upsert'] = [changed]
    elif mutation == 'remove':
        patch['remove_ids'] = [t.AT]
    elif mutation == 'all':
        patch['remove_ids'] = [e['id'] for values in schema.values() for e in values]
    else:
        changed = deepcopy(schema['classes'][0])
        changed['id'] = 'TimeCore_ModelAddition'
        patch['classes_upsert'] = [changed]
    with pytest.raises(ValueError, match='foundation|Reserved'):
        policy.patch_schema(schema, patch, {})


def test_domain_definitions_cannot_borrow_system_definition_evidence():
    schema = t.seed()
    fake = deepcopy(schema['classes'][0])
    fake.update(id='Club', origin='modeling_inference')
    schema['classes'].append(fake)
    with pytest.raises(ValueError, match='provenance'):
        policy.check_schema(schema, {})


def test_covered_temporal_need_requires_an_anchored_record_subclass():
    schema, _, _ = example()
    req = {'needs': [{'id': 'T', 'temporal': True}]}
    coverage = [{'requirement_id': 'T', 'status': 'covered'}]
    with pytest.raises(ValueError, match='Missing temporal'):
        t.require_integration(schema, [], req, coverage)
    binding = [{'requirement_id': 'T', 'class_id': 'Venue', 'kind': 'interval'}]
    with pytest.raises(ValueError, match='QualifiedFact subclass'):
        t.require_integration(schema, binding, req, coverage)
    binding[0]['class_id'] = 'NameUsage'
    assert t.require_integration(schema, binding, req, coverage)['passed']
    schema['object_properties'] = [p for p in schema['object_properties'] if p['id'] != 'namedSubject']
    with pytest.raises(ValueError, match='participant|anchor'):
        t.require_integration(schema, binding, req, coverage)


def test_parallel_temporal_property_is_rejected():
    schema, _, material = example()
    prop = deepcopy(next(p for p in schema['object_properties'] if p['id'] == t.AT))
    prop.update(id='privateTime', domain='NameUsage', semantic_role='some date')
    prop.update(origin='explicit', evidence=[{'source_id': 'p', 'quote': material['p']}])
    with pytest.raises(ValueError, match='Reuse validAt'):
        policy.patch_schema(schema, {'object_properties_upsert': [prop], 'rationale': 'Duplicate'}, material)


def test_domain_cannot_add_universal_end_requirements_to_the_module():
    schema, _, material = example()
    constraint = {'id': 'RequireEnd', 'label': 'Require end', 'description': 'Bad universal constraint',
                  'evidence': [{'source_id': 'p', 'quote': material['p']}], 'kind': 'min_cardinality',
                  'class_id': t.INTERVAL, 'property_id': t.END, 'count': 1}
    with pytest.raises(ValueError, match='constraints to system'):
        policy.patch_schema(schema, {'constraints_upsert': [constraint], 'rationale': 'Invalid'}, material)


@pytest.mark.parametrize('value,precision', [('2019', 'year'), ('2019-06', 'month'), ('2020-02-29', 'day')])
def test_precise_point_examples(value, precision):
    schema, graph, material = example('point', value, precision, 'NONE')
    s.check_graph(graph, schema, material)
    assert t.audit(schema, graph, material)['passed']


@pytest.mark.parametrize('kind', ['interval', 'open', 'none', 'status', 'unresolved'])
def test_valid_partial_vague_and_untimed_records(kind):
    schema, graph, material = example(kind)
    before = deepcopy(graph)
    s.check_graph(graph, schema, material)
    report = t.audit(schema, graph, material)
    assert report['passed'], report
    assert not report['semantics_verified'] and not report['source_coverage_verified']
    assert graph == before  # Validation never fills missing days, ends or statuses.
    assert assess_graph_quality(schema, graph)['passed']


def test_month_modifier_is_not_fabricated_as_a_day():
    schema, graph, material = example()
    assert t.audit(schema, graph, material)['passed']
    values = [f['value'] for f in graph['data_facts'] if f['predicate'] == t.VALUE]
    assert values == ['2013-08', '2015-03']
    assert next(f['value'] for f in graph['data_facts'] if f['subject'] == 'end' and f['predicate'] == t.MODIFIER) == 'START'


def test_an_orphan_interval_and_positions_block_graph_admission():
    schema, graph, _ = example()
    graph['object_facts'] = [f for f in graph['object_facts'] if f['predicate'] != t.DURING]
    assert format_audit(schema, graph)['passed']  # Old value-only audit misses the connection fault.
    quality = assess_graph_quality(schema, graph)
    assert not quality['passed']
    assert {'orphan_temporal_interval', 'orphan_temporal_position'} <= codes(quality['temporal_connectivity'])


def test_date_text_on_a_record_cannot_remain_unconnected():
    schema, graph, _ = example()
    graph['entities'] = graph['entities'][:2]
    graph['object_facts'] = graph['object_facts'][:1]
    graph['data_facts'] = [f for f in graph['data_facts'] if f['subject'] == 'usage']
    assert 'temporal_text_without_connection' in codes(t.audit(schema, graph))


def test_time_from_another_source_cannot_be_attached_to_the_record():
    schema, graph, material = example('point', '2019', 'year', 'NONE')
    for fact in graph['data_facts']:
        if fact['subject'] == 'time':
            fact['evidence'] = [{'source_id': 'other', 'quote': material['other']}]
    # Every quote is real, and all endpoint types are right; the source binding is wrong.
    s.check_graph(graph, schema, material)
    assert 'temporal_provenance_mismatch' in codes(t.audit(schema, graph, material))


def test_system_provenance_never_licenses_an_instance_fact():
    schema, graph, material = example('status')
    graph['data_facts'][-1]['evidence'] = [{'source_id': t.SOURCE_ID, 'quote': t.SOURCE_TEXT}]
    with pytest.raises(ValueError, match='exact original'):
        s.check_graph(graph, schema, material)
    assert 'system_evidence_in_instance' in codes(t.audit(schema, graph))


def test_invalid_calendar_and_raw_text_are_rejected():
    schema, graph, _ = example('point', '2019-02-29', 'day', 'NONE')
    assert 'temporal_value_invalid' in codes(t.audit(schema, graph))
    schema, graph, _ = example()
    next(f for f in graph['data_facts'] if f['predicate'] == t.RAW)['value'] = 'invented month'
    assert 'temporal_text_not_quoted' in codes(t.audit(schema, graph))


def test_reversed_interval_is_checked_only_at_matching_unmodified_precision():
    schema, graph, _ = example()
    for fact in graph['data_facts']:
        if fact['subject'] == 'begin' and fact['predicate'] == t.VALUE:
            fact['value'] = '2016-08'
        if fact['subject'] == 'end' and fact['predicate'] == t.MODIFIER:
            fact['value'] = 'NONE'
    assert 'reversed_temporal_interval' in codes(t.audit(schema, graph))


def test_enabled_requirements_must_explicitly_classify_temporal_needs():
    from fibo_hybridqa.batch_requirements_v6 import contract
    model = contract({}, foundation_enabled=True)
    need = model.model_fields['needs'].annotation.__args__[0]
    with pytest.raises(ValueError, match='temporal'):
        need.model_validate({'id': 'T', 'kind': 'attribute', 'description': 'When',
                             'tasks': [1], 'basis': 'task'})


def test_formal_drafting_reuses_the_seed_and_checks_requirement_bindings(tmp_path):
    from fibo_hybridqa import batch_requirements_v6 as br

    domain, _, material = example()
    source = {'split': 'train', 'context_id': 'small',
              'table': {'title': 'Venues', 'url': 'synthetic', 'header_rows': [0], 'cells': [
                  {'id': 'c'+str(i), 'row': i//2, 'column': i % 2, 'raw_text': value, 'links': []}
                  for i, value in enumerate(['Subject', 'Capacity', 'Venue A', '5000'])]},
              'paragraphs': [{'id': 'p', 'text': material['p'], 'wiki_id': 'Venue_A', 'linked_cells': ['c2']}]}

    class Client:
        def __init__(self):
            self.env = {'LLM_TRANSPORT_ATTEMPTS': '1'}
            self.protocol = 'fake'

        def complete(self, prompt, payload):
            title = payload['output_schema']['title']
            if title == 'TemporalRequirements':
                value = {'purpose': 'QA', 'scope': 'Dated names', 'glossary': [],
                         'modeling_distinctions': [], 'limitations': [],
                         'needs': [{'id': 'T', 'kind': 'attribute', 'description': 'Name valid time',
                                    'tasks': [1], 'basis': 'task', 'temporal': True}],
                         'competencies': [{'task': 1, 'needs': ['T'], 'question_pattern': 'When was a name used?',
                                           'answer_kind': 'text', 'limitations': []}]}
            elif title == 'Keys':
                value = {'keys': [{'class_id': cid, 'candidates': [], 'rationale': 'No universal key evidence'}
                                  for cid in payload['menus']]}
            else:
                assert t.active(payload['previous_schema'])
                patch = {kind+'_upsert': [e for e in values if not e['id'].startswith(t.PREFIX)]
                         for kind, values in domain.items()}
                value = {'schema_patch': {**patch, 'rationale': 'Source-grounded domain records'},
                         'coverage': [{'requirement_id': 'T', 'status': 'covered',
                                       'schema_ids': [t.VALUE], 'reason': 'Through the qualified record interface'}],
                         'temporal_bindings': [{'requirement_id': 'T', 'class_id': 'NameUsage', 'kind': 'interval'}],
                         'modeling_decisions': [
                             {'class_id': 'Venue', 'kind': 'entity', 'grain': 'One physical venue',
                              'owned_properties': [], 'temporal_roles': [], 'current_value_policy': 'intrinsic',
                              'identity_limitation': 'This structural fixture has no identity attribute'},
                             {'class_id': 'NameUsage', 'kind': 'history', 'grain': 'One scoped name use',
                              'owned_properties': ['namedSubject', 'nameText'], 'history_owner_property': 'namedSubject',
                              'temporal_roles': [], 'current_value_policy': 'not_applicable'}]}
            return json.dumps(value), {}, 'stop'

    sc, req, _, all_material, _ = br.draft(Client(), {'small': source},
        [{'context_id': 'small', 'question': 'When was the name used?'}], [1], t.seed(), {}, tmp_path, {})
    assert req['needs'][0]['temporal'] and t.active(sc)
    assert t.SOURCE_ID not in all_material
    report = json.loads((tmp_path/'temporal_schema_integration.json').read_text(encoding='utf-8'))
    assert report['enabled'] and report['passed'] and report['bindings'][0]['class_id'] == 'NameUsage'


def test_quarantined_temporal_facts_cannot_silently_disappear():
    schema, graph, _ = example('none')
    graph['quarantined'] = [{'item': {'id': 'rejected', 'predicate': t.AT}, 'reason': 'Wrong target'}]
    assert 'quarantined_temporal_material' in codes(t.audit(schema, graph))
    graph['quarantined'] = [{'item': {'id': 'dropped_usage', 'class_id': 'NameUsage'}, 'reason': 'Invalid source'}]
    assert 'quarantined_temporal_material' in codes(t.audit(schema, graph))


def test_the_same_interface_applies_to_employment_without_name_usage():
    schema, _, material = example('none')
    ev = [{'source_id': 'other', 'quote': material['other']}]

    def element(identifier, **fields):
        return {'id': identifier, 'label': identifier, 'description': identifier, 'evidence': ev, **fields}

    schema['classes'] += [element('Person'), element('Employer'), element('Employment', parents=[t.RECORD])]
    schema['object_properties'] += [
        element('employee', domain='Employment', range='Person', semantic_role='employee'),
        element('employer', domain='Employment', range='Employer', semantic_role='employer')]
    schema = policy.check_schema(schema, material)
    graph = {
        'entities': [{'id': i, 'class_id': c, 'label': i, 'evidence': ev}
                     for i, c in [('person', 'Person'), ('company', 'Employer'),
                                  ('job', 'Employment'), ('when', t.POSITION)]],
        'object_facts': [{'id': 'o'+str(i), 'subject': 'job', 'predicate': p, 'object': target, 'evidence': ev}
                         for i, (p, target) in enumerate([('employee', 'person'), ('employer', 'company'), (t.AT, 'when')])],
        'data_facts': [{'id': 'd'+str(i), 'subject': 'when', 'predicate': p, 'value': v, 'evidence': ev}
                       for i, (p, v) in enumerate([(t.RAW, '2019'), (t.VALUE, '2019'), (t.PRECISION, 'year')])],
        'issues': [],
    }
    s.check_graph(graph, schema, material)
    assert t.audit(schema, graph, material)['passed']
    assert assess_graph_quality(schema, graph)['passed']


def test_historical_schemas_are_not_silently_seeded_or_migrated():
    schema = policy.Schema().model_dump()
    assert not t.active(schema)
    assert t.audit(schema, {'entities': [], 'object_facts': [], 'data_facts': []})['enabled'] is False
    assert policy.check_schema(schema, {}, allow_empty=True) == schema


def test_source_id_normalization_and_batch_merge_keep_temporal_connections():
    from fibo_hybridqa import batch_graph_v6 as batch
    from fibo_hybridqa.source_units_hybridqa_v6 import expand_graph, validate_context

    schema, graph, material = example()
    source = {'context_id': 'temporal_example', 'table': {'cells': [], 'header_rows': []},
              'paragraphs': [{'id': k, 'text': v} for k, v in material.items()]}
    context = validate_context({'units': [], 'bindings': [], 'issues': []}, source)
    extracted = expand_graph(graph, source, schema, context)
    assert t.audit(schema, extracted, material)['passed']
    merged, _ = batch.merge(schema, [extracted], material, 'small_batch')
    assert t.audit(schema, merged, material)['passed']


def test_source_temporal_failure_cannot_be_lost_by_batch_merge(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import run_batch_hybridqa_v6 as batch

    schema, graph, material = example('none')
    graph['quarantined'] = [{'item': {'id': 'bad_time', 'predicate': t.AT}, 'reason': 'Wrong endpoint'}]
    source = {'context_id': 'small', 'table': {'cells': []},
              'paragraphs': [{'id': k, 'text': v} for k, v in material.items()]}
    monkeypatch.setattr(batch.legacy, 'build_graph', lambda *a: (graph, 'no_api', {}))
    monkeypatch.setattr(batch.legacy, 'export_graph', lambda *a: None)
    merged, quality = batch.batch_build(None, schema, {'small': source}, tmp_path)
    assert quality['source_temporal_failures'] == [1]
    assert not quality['passed'] and not merged['graph_quality']['passed']
    assert not quality['temporal_connectivity']['passed']
    assert quality['temporal_connectivity']['merged_graph_passed']


def test_binding_text_cannot_hide_an_extra_interval_boundary():
    schema, graph, _ = example()
    next(f for f in graph['data_facts'] if f['predicate'] == t.TEXT)['value'] = 'August 2013'
    assert 'temporal_binding_text_mismatch' in codes(t.audit(schema, graph))


def test_a_time_interval_cannot_end_at_a_business_entity():
    schema, graph, material = example()
    next(f for f in graph['object_facts'] if f['predicate'] == t.END)['object'] = 'venue'
    with pytest.raises(ValueError, match='incompatible'):
        s.check_graph(graph, schema, material)
    assert 'temporal_endpoint_type' in codes(t.audit(schema, graph))
