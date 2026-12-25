from copy import deepcopy

import pytest

from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa.schema_compatibility_v6 import report


def fixture():
    evidence = [{'source_id': 'p', 'quote': 'Assets have owners.'}]

    def element(identifier, **fields):
        return {'id': identifier, 'label': identifier, 'description': identifier, 'evidence': evidence, **fields}

    schema = policy.check_schema({
        'classes': [element('Asset'), element('Vehicle', parents=['Asset']), element('Owner')],
        'object_properties': [element('owns', domain='Owner', range='Asset', semantic_role='ownership')],
        'data_properties': [element('label', domain='Owner', datatype='string', semantic_role='label')],
        'constraints': [],
    }, {'p': 'Assets have owners.'})
    return schema, element, {'p': 'Assets have owners.'}


def test_a_new_range_class_does_not_automatically_subsume_old_types():
    before, element, material = fixture()
    prop = {**before['object_properties'][0], 'range': 'Thing'}
    with pytest.raises(ValueError, match='SCHEMA_ENDPOINT_COMPATIBILITY.*Vehicle'):
        policy.patch_schema(before, {'classes_upsert': [element('Thing')],
            'object_properties_upsert': [prop], 'rationale': 'A supposed broadening'}, material)


def test_actual_superclass_paths_preserve_old_participants():
    before, element, material = fixture()
    revised = policy.patch_schema(before, {'classes_upsert': [element('Thing'),
        {**before['classes'][0], 'parents': ['Thing']}],
        'object_properties_upsert': [{**before['object_properties'][0], 'range': 'Thing'}],
        'rationale': 'Explicit hierarchy broadening'}, material)
    audit = report(before, revised)
    range_check = next(row for row in audit['checks'] if row['endpoint'] == 'range')
    assert audit['passed'] and range_check['previously_accepted_types'] == ['Asset', 'Vehicle']


def test_hierarchy_only_change_cannot_drop_an_old_subtype():
    before, _, material = fixture()
    vehicle = {**before['classes'][1], 'parents': []}
    with pytest.raises(ValueError, match='SCHEMA_ENDPOINT_COMPATIBILITY'):
        policy.patch_schema(before, {'classes_upsert': [vehicle], 'rationale': 'Lose parent'}, material)


@pytest.mark.parametrize('kind', ['object_properties', 'data_properties'])
def test_domain_broadening_needs_owner_inheritance(kind):
    before, element, material = fixture()
    changed = {**before[kind][0], 'domain': 'Thing'}
    patch = {'classes_upsert': [element('Thing')], kind+'_upsert': [changed], 'rationale': 'Missing hierarchy'}
    with pytest.raises(ValueError, match='SCHEMA_ENDPOINT_COMPATIBILITY'):
        policy.patch_schema(before, patch, material)
    patch['classes_upsert'].append({**before['classes'][2], 'parents': ['Thing']})
    assert policy.patch_schema(before, patch, material)


def test_narrowing_cannot_hide_behind_rebuilding_the_graph():
    before, _, material = fixture()
    changed = {**before['object_properties'][0], 'range': 'Vehicle'}
    original = deepcopy(before)
    with pytest.raises(ValueError, match='SCHEMA_ENDPOINT_COMPATIBILITY'):
        policy.patch_schema(before, {'object_properties_upsert': [changed], 'rationale': 'Narrow'}, material)
    assert before == original
