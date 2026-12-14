from copy import deepcopy

import pytest

from fibo_hybridqa.football_paths_v6 import extraction_plan, reconcile, row_paths
from fibo_hybridqa.matching_policy_v6 import prepare_matching


def source(headers, values):
    cells = [dict(id=f'c{r}{j}', row=r, column=j, raw_text=text, links=[])
             for r, row in enumerate((headers, values)) for j, text in enumerate(row)]
    return dict(context_id='local', table=dict(header_rows=[0], cells=cells), paragraphs=[])


def node(key, kind, label, address):
    return dict(id=key, label=label, class_id=kind, evidence=[dict(source_id=address, quote=label)])


def edge(pid, left, right, address, quote):
    return dict(id=pid+right, predicate=pid, subject=left, object=right,
                evidence=[dict(source_id=address, quote=quote)])


def link(data, col, text):
    cell = next(c for c in data['table']['cells'] if c['id']==f'c1{col}')
    cell['links'] = [f'wiki{col}']
    data['paragraphs'].append(dict(id=f'p{col}', kind='linked_passage', wiki_id=f'wiki{col}',
                                   linked_cells=[cell['id']], text=text))


def home():
    schema = dict(classes=[dict(id='Venue', parents=[], primary_key=[['venueName']]), dict(id='Club', parents=[])],
                  object_properties=[dict(id='home', semantic_role='club_home_ground', domain='Club', range='Venue')],
                  data_properties=[dict(id='venueName', semantic_role='stadium_name', domain='Venue', datatype='string')])
    data = source(['Team'], ['Falcons'])
    link(data, 0, "Falcons Football Club . Their home ground is the North Field Stadium .")
    graph = dict(entities=[node('t','Club','Falcons','c10')], object_facts=[], data_facts=[])
    return schema, data, graph


def test_ground_from_reciprocal_link_and_single_key_is_idempotent():
    schema, data, old = home()
    updated, report = reconcile(schema, data, old)
    assert not old['object_facts'] and not old['data_facts']
    assert report['added_ground_links'][0]['passage'] == 'p0'
    assert updated['data_facts'][0]['value'] == 'North Field Stadium'
    relation, = updated['object_facts']
    assert [ref['source_id'] for ref in relation['evidence']] == ['c10','p0']
    assert relation['subject']=='t' and relation['object']==updated['data_facts'][0]['subject']
    assert reconcile(schema, data, updated)[0] == updated


def test_production_graph_expansion_validates_and_canonicalizes_the_patch():
    from fibo_hybridqa.source_units_hybridqa_v6 import expand_graph
    schema, data, graph = home()
    built = expand_graph(dict(graph, issues=[]), data, schema, dict(units=[], bindings=[]))
    assert built['quarantined'] == []
    assert built['object_facts'][0]['id'].startswith('O_')
    assert built['data_facts'][0]['id'].startswith('D_')
    assert built['object_facts'][0]['object'] == built['data_facts'][0]['subject']


@pytest.mark.parametrize('mutation', ['missing_page','one_way','two_actors','another_key','ambiguous_role',
                                      'past_tense','negated','other_ground','two_links'])
def test_no_unsupported_home_link(mutation):
    schema, data, old = home()
    page = data['paragraphs'][0]
    if mutation=='missing_page':
        data['paragraphs'] = []
    elif mutation=='one_way':
        page['linked_cells'] = []
    elif mutation=='two_actors':
        old['entities'].append(node('other','Club','Falcons','c10'))
    elif mutation=='another_key':
        schema['classes'][0]['primary_key'].append(['country'])
    elif mutation=='ambiguous_role':
        schema['object_properties'].append(dict(schema['object_properties'][0], id='other'))
    elif mutation=='two_links':
        data['table']['cells'][-1]['links'].append('second')
    elif mutation=='other_ground':
        old['entities'].append(node('other','Venue','Elsewhere','c10'))
        old['object_facts'].append(edge('home','t','other','c10','Falcons'))
    else:
        page['text'] = page['text'].replace('ground is', 'ground was' if mutation=='past_tense' else 'ground is not')
    assert reconcile(schema, data, old)[0] == old


def test_sponsor_uses_role_even_if_columns_are_swapped_or_empty():
    schema = dict(object_properties=[dict(id='backs', semantic_role='team_shirt_sponsor',
                                          domain='Team', range='Company')])
    data = source(['Team', 'Kit manufacturer', 'Shirt sponsor'], ['T', 'A', 'B'])
    graph = dict(entities=[node('t','Team','T','c10'), node('a','Company','A','c11'),
                           node('b','Company','B','c12')], data_facts=[],
                 object_facts=[edge('backs','t','a','c11','A'), edge('backs','t','b','c12','B')])
    for expected in ['b','a']:
        filtered, report = reconcile(schema, data, graph)
        assert [x['object'] for x in filtered['object_facts']] == [expected]
        assert report['quarantined'][0]['reason']=='manufacturer_as_sponsor'
        assert row_paths(schema, data, filtered)[0]['status']=='witnessed'
        a, b = data['table']['cells'][1:3]
        a['raw_text'], b['raw_text'] = b['raw_text'], a['raw_text']
    data['table']['cells'][-1]['raw_text'] = ''
    graph['object_facts'].pop()
    assert not reconcile(schema, data, graph)[0]['object_facts']
    data['table']['cells'][1]['raw_text'] = 'Unknown role'
    assert reconcile(schema, data, graph)[0] == graph


def test_unique_player_season_record_and_all_three_cells_required():
    schema = dict(object_properties=[dict(id=k, semantic_role='season_'+k, domain='Entry', range=k.title())
                                     for k in ('player','club')],
                  data_properties=[dict(id='year', semantic_role='season_year', domain='Entry', datatype='integer')])
    data = source(['Season','Player','Club'], ['2016','P','C'])
    graph = dict(entities=[node('a','Entry','P','c11'),node('b','Entry','P','c11'),
                           node('p','Player','P','c11'),node('c','Club','C','c12')],
                 data_facts=[dict(id='year', predicate='year', subject='a', value='2016',
                                  evidence=[dict(source_id='c10',quote='2016')])],
                 object_facts=[edge('player','a','p','c11','P'),edge('club','a','c','c12','C')])
    assert row_paths(schema, data, graph)[0]['status']=='witnessed'
    for kind in ('record','year','two_years','stale_quote'):
        changed = deepcopy(graph)
        if kind=='record':
            changed['object_facts'][1]['subject']='b'
        elif kind=='year':
            changed['data_facts'][0]['value']='2017'
        elif kind=='two_years':
            changed['data_facts'].append(dict(changed['data_facts'][0], id='next', value='2017'))
        else:
            changed['object_facts'][0]['evidence'][0]['quote']='incorrect'
        assert row_paths(schema, data, changed)[0]['status']=='review'


def test_different_person_page_does_not_support_coach_history():
    schema = dict(object_properties=[dict(id='played', semantic_role='coach_former_club',
                                          domain='Coach', range='Club')])
    data = source(['Team','Coach','Captain'], ['A','John Smith','Paul Green'])
    link(data, 1, 'John Smith coached A.')
    link(data, 2, 'Paul Green played for B.')
    graph = dict(entities=[node('coach','Coach','John Smith','c11'),node('club','Club','B','p2')],
                 data_facts=[], object_facts=[edge('played','coach','club','p2','played for B')])
    filtered, report = reconcile(schema, data, graph)
    assert not filtered['object_facts']
    assert report['unresolved'][0]['passages']==['p1']
    data['paragraphs'][1]['text'] = 'Paul Green and John Smith played for B.'
    assert reconcile(schema, data, graph)[0]==graph


def test_exact_name_key_precedes_fuzzy_and_keeps_ambiguity():
    schema = dict(classes=[dict(id='Club',primary_key=[['title']])],
                  data_properties=[dict(id='title', domain='Club', datatype='string', semantic_role='club_name')])
    graph = dict(entities=[dict(id=i, type='Club', properties={'name':'Long Football Club', 'title':'LFC'})
                           for i in ('1','2')])
    def lookup(**kwargs):
        return prepare_matching('lookup_entities', dict(name_query='lfc', **kwargs), graph, schema)
    assert lookup()['entity_ids']==['1','2']
    assert lookup(entity_ids=['1'])['entity_ids']==['1']
    graph['entities'][1]['properties']['name']='LFC'
    assert lookup()['entity_ids']==['2']
    schema['classes'][0]['primary_key'].append(['year'])
    assert lookup(entity_ids=['1'])['name_query']=='lfc'
    assert extraction_plan({}, {}) == []
