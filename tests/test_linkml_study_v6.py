from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from study_linkml_v6 import audit_row, columns, compile_template, learn, mentions, row_queries


def schema():
    return dict(classes=[dict(id='Club',primary_key=[['clubName']]),
                         dict(id='Stadium',primary_key=[['stadiumName']])],
                object_properties=[dict(id='homeGround',domain='Club',range='Stadium',description='ground')],
                data_properties=[dict(id='clubName',domain='Club',datatype='string',description='club'),
                                 dict(id='stadiumName',domain='Stadium',datatype='string',description='venue'),
                                 dict(id='stadiumCapacity',domain='Stadium',datatype='integer',
                                      label='Capacity',description='seats')])


def test_distinct_page_support_and_ambiguous_headers():
    cells = [dict(id='h',column=1,row=0,raw_text='Venue'),dict(id='c',column=1,row=1,raw_text='Ground')]
    t = dict(url='https://example.org/wiki/League',cells=cells)
    fact = dict(id='a',predicate='stadiumName',evidence=[dict(source_id='c',quote='Ground')])
    graphs = [dict(context_id=k,data_facts=[fact,dict(fact,id='b')]) for k in ('one','two')]
    sources = {k:dict(table=deepcopy(t)) for k in ('one','two')}
    counts = learn(sources,graphs,['stadiumName'])
    assert counts['stadiumName']=={'venue':1}
    sources['two']['table']['url']+='2'
    counts = learn(sources,graphs,['stadiumName'])
    assert counts['stadiumName']=={'venue':2}
    template = compile_template(schema(),counts)
    slots = {k:v['aliases'] for k,v in template['slots'].items() if 'aliases' in v}
    assert columns(['Club','Venue','Capacity'],slots)['stadiumName']==1
    assert columns(['Club','Venue','Stadium','Capacity'],slots) is None
    assert columns(['Club','Venue','Coach'],slots) is None
    broken = schema()
    broken['data_properties'][-1]['datatype']='string'
    with pytest.raises(ValueError,match='integer'):
        compile_template(broken,counts)


def test_conflicting_evidence_stays_separate_and_requires_reciprocal_link(tmp_path):
    cells = {k:dict(id='urn:cell:'+k,raw_text=v,links=[],row=1)
             for k,v in [('clubName','Red'),('stadiumName','Hall'),('stadiumCapacity','5,500')]}
    cells['stadiumName']['links']=['wiki']
    text = 'After renovation the capacity is 8,144 .'
    page = dict(id='urn:passage:one',wiki_id='wiki',linked_cells=[],text=text)
    assert audit_row(cells,{'wiki':page},set())['status']=='broken_link'
    page['linked_cells']=['urn:cell:stadiumName']
    row = audit_row(cells,{'wiki':page},set())
    assert row['status']=='different' and row['table_value']==5500
    hit, = row['hits']
    assert text[slice(*hit['span'])]==hit['quote'] and hit['value']==8144
    stats = row_queries([dict(row,uid='league')],tmp_path)
    assert stats['pooled_ambiguous']==1 and stats['table_team_unique']==1
    page['text']+=' It now holds 9,000 people .'
    assert audit_row(cells,{'wiki':page},set())['status']=='multiple'
    cells['stadiumName']['links'].append('other')
    assert audit_row(cells,{'wiki':page},set())['status']=='review_row'
    assert not mentions('Founded in 1900 with a capacity of 1,23 .')
