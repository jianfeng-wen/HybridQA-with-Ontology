from copy import deepcopy

import pytest

from fibo_hybridqa.schema_plans_v6 import passage_obligations, schema_plans, season_span


@pytest.mark.parametrize('label,start', [('1999/00',1999), ('2001–02',2001), (' 2014 - 2015 ',2014)])
def test_season_preserves_literal_without_inventing_a_date(label, start):
    assert season_span(label)==dict(label=label, start_year=start, end_year=start+1)


@pytest.mark.parametrize('label', ['1999','1988/90','2013/12','2020/2020','9999/00','2019-20-21','20/21'])
def test_ambiguous_or_nonconsecutive_seasons(label):
    assert season_span(label) is None


def example():
    source = dict(context_id='new',table=dict(header_rows=[0], cells=[
        dict(id='new:cell:0:0',row=0,column=0,raw_text='Date'),
        dict(id='new:cell:0:1',row=0,column=1,raw_text='Director'),
        dict(id='new:cell:1:1',row=1,column=1,raw_text='A. Lee',links=['Lee'])]),
        paragraphs=[dict(id='page',kind='linked_passage',wiki_id='Lee',
                         linked_cells=['new:cell:1:1'],text='Alex Lee directed Green Fields.')])
    schema = dict(classes=[dict(id='Film',primary_key=[['date'],['director']])],
        data_properties=[dict(id='date',domain='Film',datatype='string',
                              evidence=[dict(source_id='past:cell:0:4',quote='Date')])],
        object_properties=[dict(id='director',domain='Film',range='Person',evidence=[
            dict(source_id='past:cell:0:3',quote='Director'), dict(source_id='page',quote='directed Green Fields')])])
    actor = dict(id='a',class_id='Person',label='Alex Lee',
                 evidence=[dict(source_id='new:cell:1:1',quote='A. Lee')])
    graph = dict(entities=[actor,dict(id='b',class_id='Film',label='Green Fields',evidence=[])],
                 object_facts=[dict(id='f',subject='b',object='a',predicate='director',
                                    evidence=[dict(source_id='page',quote='Alex Lee directed Green Fields.')])])
    return source, schema, graph


def test_plans_use_schema_evidence_even_after_columns_move():
    source, schema, _ = example()
    before = deepcopy((source,schema))
    plan, = schema_plans(schema, source)
    assert plan['shared_origins']==['past']
    assert {x['predicate']:x['column'] for x in plan['fields']}=={'director':1,'date':0}
    assert (source,schema)==before
    schema['object_properties'][0]['evidence'][0]['source_id']='other:cell:0:1'
    assert schema_plans(schema, source)[0]['status']=='review_mixed_origins'
    source['table']['cells'].append(dict(id='repeat',column=2,row=0,raw_text='director'))
    assert not schema_plans(schema, source)


def test_no_implicit_header_or_partial_key():
    source, schema, _ = example()
    schema['data_properties'][0]['evidence'][0]['source_id']='past:cell:1:0'
    assert not schema_plans(schema,source)
    schema['data_properties'][0]['evidence'][0]['source_id']='new:cell:0:0'
    schema['data_properties'][0]['evidence'][0]['quote']='stale'
    assert not schema_plans(schema,source)


def test_topic_can_be_object_and_wrong_direction_is_not_support():
    source, schema, graph = example()
    claim, = passage_obligations(schema, source, graph)
    assert claim['side']=='object' and claim['fact_ids']==['f']
    graph['object_facts'][0].update(subject='a', object='b')
    assert passage_obligations(schema, source, graph)[0]['status']=='review_statement'
    schema['object_properties'][0].update(domain='Person')
    assert passage_obligations(schema, source, graph)[0]['status']=='verify_direction'


def test_mismatched_biography_and_competing_topics_are_not_accepted():
    source, schema, graph = example()
    page = source['paragraphs'][0]
    page['text']='Someone else directed Green Fields. Alex Lee was born in 1988.'
    assert passage_obligations(schema,source,graph)[0]['status']=='verify_topic'
    page['text']='Alex Lee directed Green Fields.'
    graph['entities'].append(dict(graph['entities'][0],id='another'))
    assert passage_obligations(schema,source,graph)[0]['status']=='ambiguous'
    page['linked_cells']=[]
    assert passage_obligations(schema,source,graph)[0]['status']=='verify_topic'
    page['text']='Alex Lee'
    assert not passage_obligations(schema,source,graph)
