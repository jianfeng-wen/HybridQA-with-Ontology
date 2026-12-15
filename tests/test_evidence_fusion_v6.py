from copy import deepcopy

import pytest
from rdflib import Graph
from rdflib.namespace import PROV

from fibo_hybridqa.evidence_fusion_v6 import (
    add_role, dated, eligible, local_anchors, lookup, observe, passage_candidates, relaxed, row_graph,
    segments, violations,
)


def cell(text, *links, key='urn:cell', column=1):
    return dict(id=key, links=list(links), raw_text=text, row=1, column=column)


def test_local_role_inference_retracts_with_evidence_and_cannot_cross_pages():
    c = cell('United', 'A')
    page = dict(kind='linked_passage', text='United is a football club .', linked_cells=[c['id']],
                wiki_id='A', id='urn:passage')
    same = cell('United', key='urn:other')
    later = cell('United', key='urn:later')
    table = dict(url='https://example.org/wiki/2012_League')
    entries = [(table, c), (table, same), (dict(url='https://example.org/wiki/2013_League'), later)]
    for data, result in [(page, {c['id'], same['id']}), (dict(page, linked_cells=[]), set()),
                         (dict(page, text='A football club and a national football team .'), set())]:
        g = Graph()
        for _, obj in entries:
            add_role(g, obj, 'Team', {'A': data})
        local_anchors(g, entries)
        assert eligible(g) == result
        assert eligible(g) == result
    dup = Graph()
    for _, obj in entries:
        add_role(dup, obj, 'Team', {'A': page})
    local_anchors(dup, entries+[(table, cell('United', 'B', key='urn:ambiguous'))])
    assert eligible(dup) == {c['id']}


def test_expanded_evidence_needs_football_and_a_sports_club():
    obj = cell('United', 'A')
    for sport, expected in [('football', {obj['id']}), ('cycling', set())]:
        page = dict(kind='linked_passage', linked_cells=[obj['id']], wiki_id='A', id='urn:p',
                    text=f'United is a sports club . It has a {sport} section .')
        g = Graph()
        add_role(g, obj, 'Team', {'A': page}, expanded=True)
        assert eligible(g) == expected


def test_multiple_links_and_compound_names_do_not_imply_multiple_objects():
    assert segments(cell('North Stadium , City', '/wiki/North_Stadium', '/wiki/City'),
                    'homeGround') == [('North Stadium', None)]
    assert not segments(cell('North Stadium , East Stadium'), 'homeGround')
    assert segments(cell('A Stadium B Stadium', '/wiki/A_Stadium', '/wiki/B_Stadium'),
                    'homeGround') == [('A Stadium', None), ('B Stadium', None)]
    assert segments(cell('X and Y', '/wiki/X_and_Y'), 'teamShirtSponsor') == [('X and Y', None)]
    assert not segments(cell('X & Y'), 'teamShirtSponsor')
    assert segments(cell('A ( home kit ) B ( away kit )'), 'teamShirtSponsor') == [('A', 'home'), ('B', 'away')]


def test_counterfactual_changes_only_one_maximum_and_preserves_source_spans():
    role = 'teamShirtSponsor'
    schema = dict(classes=[dict(id='Team', primary_key=[['name']], parents=[]),
                           dict(id='Company', primary_key=[['brand']], parents=[])],
                  data_properties=[dict(id='name', domain='Team', label='name', datatype='string'),
                                   dict(id='brand', domain='Company', label='brand', datatype='string')],
                  object_properties=[dict(id=role, domain='Team', range='Company', label='sponsor')],
                  constraints=[dict(id='max', kind='max_cardinality', property_id=role,
                                    class_id='Team', count=1)])
    subject = cell('United', key='urn:team', column=0)
    target = cell('Acme / Global')
    source = dict(context_id='urn:table', table=dict(header_rows=[0], cells=[subject, target]), paragraphs=[])
    original = deepcopy((schema, source))
    fn = dict(schema_dependencies=['name', role, 'brand'])
    args = (schema, fn, source, subject, target, role, ('name', 'brand'))
    parts = segments(target, role)
    graph = row_graph(*args, parts)
    assert len(graph['object_facts']) == 2
    assert violations(schema, graph)[0]['constraint'] == 'max'
    assert not violations(relaxed(schema, role), graph)
    assert (schema, source) == original
    with pytest.raises(ValueError):
        row_graph(*args, parts[:1])
    with pytest.raises(ValueError):
        row_graph(*args, [('Acme', 'home')])


@pytest.mark.parametrize('sentence', [
    'The stadium holds 35,000 spectators and was built in 1999 .',
    'The stand of the stadium holds 4,000 people in 1999 .',
    'The proposed stadium holds 4,000 people in 1999 .',
    'The stadium holds 4,000 people in 1999-2000 .',
])
def test_year_near_capacity_is_not_sufficient(sentence):
    assert dated(sentence, True)
    assert not dated(sentence)


def test_event_query_conflict_undated_and_table_scope_are_separate():
    g = Graph()
    for i, capacity in enumerate(['20,000', '25,000']):
        passage = f'The capacity was reduced from 40,000 seats to {capacity} seats in May 2012 .'
        hit, = dated(passage)
        sid = f'urn:p{i}'
        observe(g, 'Arena', sid, material={sid: passage}, **hit)
        result = lookup(g, 'Arena', 2012, 'change')
        assert result['status'] == ('conflict' if i else 'found')
        assert result['value'] == (None if i else 20000)
    observe(g, 'Arena', 'urn:c', 'table', 30000, '30,000', 0, {'urn:c': '30,000'}, 2012, 'table')
    assert lookup(g, 'Arena', 2012, 'table', 'table')['value'] == 30000
    assert lookup(g, 'Arena', 2012, 'table', 'other')['status'] == 'unknown'
    assert lookup(g, 'Arena', 2013, 'change')['status'] == 'unknown'
    assert lookup(g, 'Arena', 2012, 'reported')['status'] == 'unknown'
    with pytest.raises(ValueError):
        observe(g, 'Arena', 'urn:p', 'undated', 25000, '25,000', 0, {'urn:p': '25,000'}, 2012)
    with pytest.raises(ValueError):
        observe(g, 'Arena', 'urn:p', 'reported', 25000, '25,000', 0, {'urn:p': '25,000'}, 2012)
    g.remove((None, PROV.wasDerivedFrom, None))
    assert lookup(g, 'Arena', 2012, 'change')['status'] == 'unknown'


def test_undated_number_never_promotes_to_a_year():
    graph = Graph()
    quote = 'holds 15,000'
    observe(graph, 'Arena', 'urn:page', 'undated', 15000, quote, 0, {'urn:page': quote})
    assert passage_candidates(graph, 'Arena', 'urn:page') == [dict(value=15000, quote=quote, offset=0)]
    assert not passage_candidates(graph, 'Other', 'urn:page')
    assert not passage_candidates(graph, 'Arena', 'urn:other')
    assert lookup(graph, 'Arena', 2011, 'reported')['status'] == 'unknown'
