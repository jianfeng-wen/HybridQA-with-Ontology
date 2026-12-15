from copy import deepcopy

import pytest

from fibo_hybridqa.constraint_diagnosis_v6 import (
    authorize, bounded_variant, decision, reference_repairs, row_evidence, source_partitions,
)
from fibo_hybridqa.sequential_schema_v4 import digest


def schema(origin='modeling_inference'):
    return dict(constraints=[dict(id='upper', property_id='homeGround', kind='max_cardinality',
                                  count=1, origin=origin, evidence=[{'quote': 'old'}])])


def example():
    team = dict(id='t', row=1, column=0, raw_text='Example', links=[])
    venue = dict(id='v', row=1, column=1, raw_text='A Stadium B Stadium',
                 links=['/wiki/A_Stadium', '/wiki/B_Stadium'])
    pages = [dict(id=k, wiki_id=w, linked_cells=['v'], text=k+' is a stadium .', kind='linked_passage')
             for k,w in zip(('A','B'), venue['links'])]
    headers = [dict(id=f'h{i}', row=0, column=i, raw_text=name) for i,name in enumerate(['Team','Stadium'])]
    src = dict(table=dict(cells=[team,venue,*headers], url='https://example.org/wiki/2010_K-League'), paragraphs=pages)
    return src, team, venue, [('A Stadium', None), ('B Stadium', None)]


def witness():
    return row_evidence(*example(), 'homeGround')


def test_distinct_mentions_need_source_anchors():
    src, team, venue, parts = example()
    assert witness()['reason'] == 'supported'
    src['table']['url'] = 'https://example.org/wiki/2012_K_League'
    assert witness()['family'] == row_evidence(src, team, venue, parts, 'homeGround')['family']
    src['paragraphs'][0]['linked_cells'] = []
    assert row_evidence(src, team, venue, parts, 'homeGround')['reason'] == 'missing_passage'
    venue['links'] *= 2
    assert row_evidence(src, team, venue, parts, 'homeGround')['reason'] == 'repeated_link'
    venue['links'] = []
    assert row_evidence(src, team, venue, parts, 'homeGround')['reason'] == 'insufficient_links'


def test_wrong_column_does_not_challenge_the_schema():
    src, team, venue, parts = example()
    src['table']['cells'][-1]['raw_text'] = 'City'
    assert row_evidence(src, team, venue, parts, 'homeGround')['reason'] == 'unverified_header'


def test_same_body_redirect_and_qualified_rows_do_not_vote():
    src, team, venue, parts = example()
    src['paragraphs'][0]['text'] = src['paragraphs'][1]['text']
    assert row_evidence(src, team, venue, parts, 'homeGround')['reason'] == 'possible_redirect'
    assert row_evidence(src, team, venue, [(parts[0][0], 'home'), parts[1]], 'homeGround')['reason'] == 'qualified'
    team['row'] = 2
    assert row_evidence(src, team, venue, parts, 'homeGround')['reason'] == 'invalid_row'


def test_linked_identity_projection_requires_disjoint_verified_rows():
    src, team, venue, _ = example()
    facts = [dict(id=k, subject='s', predicate='city', object=k,
                  evidence=[dict(source_id=k, quote=k+' is a stadium')]) for k in ('A', 'B')]
    assert not source_partitions(src, facts)
    b = venue['links'].pop()
    src['table']['cells'].append(dict(id='v2', row=2, column=1, links=[b]))
    src['paragraphs'][1]['linked_cells'] = ['v2']
    assert len(source_partitions(src, facts)) == 2
    facts[1]['evidence'][0]['quote'] = 'fabricated'
    assert not source_partitions(src, facts)


def test_counterfactual_does_not_reuse_old_evidence_or_edit_asserted_rule():
    original = schema()
    before = deepcopy(original)
    evidence = [dict(source_id='v', quote='A Stadium B Stadium')]
    result = bounded_variant(original, 'homeGround', 2, evidence)
    assert result['constraints'][0]['evidence'] == evidence
    assert original == before
    for sc, count, ev in [(schema('explicit'), 2, evidence), (original, 0, evidence), (original, 2, [])]:
        with pytest.raises(ValueError):
            bounded_variant(sc, 'homeGround', count, ev)


def test_reference_program_is_pinned(tmp_path):
    pytest.importorskip('clingo')
    p = tmp_path/'rules.pl'
    p.write_text('not the reference program',encoding='utf8')
    with pytest.raises(ValueError):
        reference_repairs(p, 2)


def support():
    a = witness()
    b = dict(a, family='other', subject='different', source='v2',
             anchors=[{'fingerprint':'X'}, {'fingerprint':'Y'}])
    return a, b


def test_optimum_rejects_pseudoreplication_and_declines_overfitting_single_outliers():
    pytest.importorskip('clingo')
    a, b = support()
    def limit(rows, sc=None):
        return decision(sc or schema(), 'homeGround', rows)['candidate']
    for field in ['family', 'subject', 'anchors']:
        assert limit([a, dict(b, **{field:a[field]})]) == 1
    assert limit([a, b]) == 2
    assert limit([a, dict(b, size=4)]) == 2
    assert limit([a, b], schema('explicit')) == 1
    assert limit([a, dict(b, reason='missing_passage')]) == 1


def test_solver_beats_greedy_and_rechecks_live_support():
    pytest.importorskip('clingo')
    a, b = support()
    bridge = dict(a, source='first', subject=b['subject'])
    data = [bridge, a, b]
    policy = decision(schema(), 'homeGround', data)
    assert set(policy['witnesses'][2]) == {'v','v2'}
    assert authorize(schema(), {}, policy, [a], a, {}, {}) == 'no_replication'
    assert authorize(schema(), {}, policy, [a,b], a, {}, {}) == 'stale_proposal'
    row = dict(a, graph=digest({}), function=digest({}))
    assert authorize(schema(), {}, policy, data, row, {'changed':1}, {}) == 'stale_projection'
    policy['trial_sha256'] = digest({'old':True})
    assert authorize(schema(), {}, policy, data, row, {}, {}) == 'stale_schema'
