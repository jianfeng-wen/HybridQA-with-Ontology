from copy import deepcopy

import pytest

from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.identity_migration_v6 import (
    Anchors, KEY, capacity_unit, city_alias, extend_schema, migrate, page_reference, proposals,
    resolve_name, resolve_page, scoped_function,
)


def fixture():
    def cell(i,j,text,links):
        return dict(id=f'c{i}{j}', row=i, column=j, raw_text=text, links=links)
    cells = [cell(0,j,h,[]) for j,h in enumerate(['Team','Venue','Location','Capacity'])]
    pages = []
    src = dict(context_id='case',table=dict(cells=cells,header_rows=[0]),paragraphs=pages)
    entities, data, edges = [], [], []
    g = dict(entities=entities,data_facts=data,object_facts=edges,issues=[])
    def ref(key,quote):
        return dict(source_id=key,quote=quote)
    def node(key,cls,label,proof):
        entities.append(dict(id=key,class_id=cls,label=label,evidence=proof))
    def literal(u,p,v,proof):
        data.append(dict(id='D'+str(len(data)),subject=u,predicate=p,value=v,unit=None,evidence=proof))
    def edge(u,p,v,proof):
        edges.append(dict(id='O'+str(len(edges)),subject=u,predicate=p,object=v,evidence=proof))
    proof = [ref('c11','Park'),ref('c21','Park')]
    node('s','Stadium','Park',proof)
    literal('s','stadiumName','Park',proof)
    for i, city in enumerate(('North','South'),1):
        wiki = '/wiki/Park_'+city
        club = 'Club'+city
        cells.extend([cell(i,0,club,[]),cell(i,1,'Park',[wiki]),
                      cell(i,2,city,[]),cell(i,3,str(i*1000),[])])
        pages.append(dict(id='p'+city,kind='linked_passage',linked_cells=[f'c{i}1'],wiki_id=wiki,
                          text='Park is in '+city))
        cr, tr = [ref(f'c{i}2',city)], [ref(f'c{i}0',club)]
        node(city,'City',city,cr)
        node(club,'Club',club,tr)
        literal(city,'cityName',city,cr)
        literal(club,'clubName',club,tr)
        edge('s','stadiumCity',city,[ref('p'+city,'Park is in '+city)])
        edge(club,'homeGround','s',[proof[i-1]])
    keys = [('Stadium','stadiumName'),('City','cityName'),('Club','clubName')]
    sc = dict(classes=[dict(id=c,parents=[],primary_key=[[p]]) for c,p in keys],
              data_properties=[dict(id=p,domain=c,datatype='string') for c,p in keys],
              object_properties=[dict(id='stadiumCity',domain='Stadium',range='City'),
                                 dict(id='homeGround',domain='Club',range='Stadium')],constraints=[])
    return src,g,extend_schema(sc,[page_reference(p) for p in pages])


def test_split_preserves_incoming_and_outgoing_edges_and_scopes_lookup():
    src,g,sc = fixture()
    original = deepcopy((src,g,sc))
    after, record = migrate(sc,g,src)
    assert (src,g,sc)==original
    assert not binding_issues(sc,after) and not record['review']
    assert len(record['lineage'])==6
    assert resolve_name(sc,src,after,record,'Park')['status']=='ambiguous'
    assert resolve_name(sc,src,after,record,'Park','Elsewhere')['status']=='unknown'
    for city in ['North','South']:
        wiki = '/wiki/Park_'+city
        child = resolve_page(sc,src,after,record,wiki)
        assert resolve_name(sc,src,after,record,'park',city)['stadium_page']==wiki
        assert {f['subject'] for f in after['object_facts'] if f['object']==child}=={'Club'+city}
        assert {f['object'] for f in after['object_facts'] if f['subject']==child}=={city}
        assert [f['value'] for f in after['data_facts'] if f['subject']==child and f['predicate']==KEY]==[wiki]
    with pytest.raises(ValueError,match='Unknown'):
        resolve_page(sc,src,after,record,'/wiki/unknown')
    reverse = deepcopy(src)
    reverse['paragraphs'].reverse()
    assert migrate(sc,g,reverse)[1]['mapping']==record['mapping']


@pytest.mark.parametrize('change',['withdraw','same_page','same_text','same_city'])
def test_do_not_split_unproven_conflict(change):
    src,g,sc = fixture()
    if change=='withdraw':
        src['paragraphs'][1]['linked_cells']=[]
    if change=='same_page':
        src['paragraphs'][1]['wiki_id']='/wiki/Park_North'
    if change=='same_text':
        src['paragraphs'][1]['text']=src['paragraphs'][0]['text']
        g['object_facts'][2]['evidence'][0]['quote']=src['paragraphs'][1]['text']
    if change=='same_city':
        g['object_facts'][2]['object']='North'
    assert not proposals(g,Anchors(src))
    with pytest.raises(ValueError,match='No safe'):
        migrate(sc,g,src)


def test_wrong_club_or_withdrawn_source_blocks_use():
    src,g,sc = fixture()
    valid, cert = migrate(sc,g,src)
    wrong = deepcopy(g)
    wrong['object_facts'][1]['subject']='ClubSouth'
    invalid, report = migrate(sc,wrong,src)
    assert report['review'][0]['reasons']==['wrong_club_row']
    with pytest.raises(ValueError,match='incomplete'):
        resolve_page(sc,src,invalid,report,'/wiki/Park_North')
    src['paragraphs'][0]['linked_cells']=[]
    with pytest.raises(ValueError,match='Stale'):
        resolve_page(sc,src,valid,cert,'/wiki/Park_North')


def test_no_link_fallback_requires_agreement_on_all_three_fields():
    src,_,_ = fixture()
    row = [dict(c,row=3,id='extra'+c['id'],links=[]) for c in src['table']['cells'] if c['row']==1]
    src['table']['cells'].extend(row)
    a = Anchors(src)
    parts = {p['wiki_id']:p for p in src['paragraphs']}
    assert a.unlinked(row[1],parts)=='/wiki/Park_North'
    row[3]['raw_text']='2000'
    assert a.unlinked(row[1],parts) is None
    row[3]['raw_text']='1000'
    row[2]['raw_text']='South'
    assert a.unlinked(row[1],parts) is None


def test_rebind_count_only_after_checking_value_and_header():
    src,_,_ = fixture()
    unit = dict(kind='count',unit='people',multiplier='1',
                evidence=[dict(source_id='c03',quote='Capacity'),dict(source_id='c13',quote='1000')])
    f = dict(predicate='stadiumCapacity',value='2000',unit=unit,evidence=[dict(source_id='c23',quote='2000')])
    assert capacity_unit(f,Anchors(src))['evidence'][-1]==f['evidence'][0]
    assert unit['evidence'][-1]['quote']=='1000'
    with pytest.raises(ValueError):
        capacity_unit(dict(f,value='200'),Anchors(src))


def test_city_alias_requires_exact_name_article_and_backlink():
    src,_,_ = fixture()
    city = next(c for c in src['table']['cells'] if c['id']=='c12')
    city.update(raw_text='Norte',links=['/wiki/North'])
    page = dict(kind='linked_passage',id='city',wiki_id='/wiki/North',linked_cells=['c12'],
                text='North ( also known as Norte ) is a city .')
    src['paragraphs'].append(page)
    f = dict(value='North',evidence=[dict(source_id='city',quote='North')])
    assert city_alias(src,f,'Norte') and not city_alias(src,f,'Nor')
    page['linked_cells']=[]
    assert not city_alias(src,f,'Norte')


def test_lookup_rewrite_never_discards_extra_filters():
    args = dict(entity_types=['Stadium'],name_query={'$param':'stadium_name'},property_filters={'x':'y'})
    with pytest.raises(ValueError,match='Unsupported'):
        scoped_function(dict(steps=[dict(operator='lookup_entities',arguments=args)]))
