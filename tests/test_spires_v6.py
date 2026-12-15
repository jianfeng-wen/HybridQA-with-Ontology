from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.spires_v6 import candidate_graph, compile_function, compile_projection
from fibo_hybridqa.sequential_schema_v4 import digest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from study_spires_v6 import anchored, classify_empty, flat_template, nest
from audit_spires_passages_v6 import evidence, rule_only


def example():
    schema = dict(
        classes=[dict(id=k,primary_key=[[name]],parents=[]) for k,name in
                 [('Club','clubName'),('Venue','venueName')]],
        object_properties=[dict(id='clubGround',label='home ground',domain='Club',range='Venue')],
        data_properties=[dict(id='clubName',label='club',domain='Club',datatype='string'),
                         dict(id='venueName',label='ground',domain='Venue',datatype='string'),
                         dict(id='seats',label='seating capacity',domain='Venue',datatype='integer',
                              numeric_role='quantity')],
        constraints=[dict(id='GroundRequired',class_id='Club',property_id='clubGround',
                          count=1,kind='exact_cardinality')])
    cells = [dict(id='c',row=1,column=0,raw_text='Red',links=['wiki2']),
             dict(id='v',row=1,column=1,raw_text='Arena',links=['wiki'])]
    source = dict(context_id='test',table=dict(header_rows=[0],cells=cells),paragraphs=[
        dict(id='p',kind='linked_passage',wiki_id='wiki',linked_cells=['v'],text='Arena holds 4,000 people.')])
    bindings = dict(clubName=dict(source_id='c',quote='Red'),venueName=dict(source_id='v',quote='Arena'),
                    seats=dict(source_id='p',quote='holds 4,000',count_unit='people',via='v'))
    result = dict(club_name='Red',club_ground=dict(venue_name='Arena',seats='4000'))
    return schema,source,bindings,result


def test_projection_adds_required_role_and_keys_without_domain_specific_names():
    schema,source,bindings,result = example()
    original = digest([schema,source,bindings,result])
    plan = compile_projection(schema,'Club',['seats'])
    assert set(plan['mapping'].values())=={'clubName','venueName','clubGround','seats'}
    assert compile_function(schema,dict(schema_dependencies=['clubGround','seats']))==plan
    assert plan['template']['slots']['club_ground']['inlined']
    assert set(flat_template(plan)['slots'])=={'club_name','venue_name','seats'}
    template,fixed = anchored(plan,{'bindings':bindings})
    assert list(template['slots'])==['seats']
    assert nest(plan,dict(fixed,seats='4000'))==result
    graph = candidate_graph(schema,plan,source,bindings,result)
    assert len(graph['entities'])==2
    assert [e['predicate'] for e in graph['object_facts']]==['clubGround']
    quantity, = [f for f in graph['data_facts'] if f['predicate']=='seats']
    assert quantity['value']=='4000' and quantity['evidence'][0]['source_id']=='p'
    assert digest([schema,source,bindings,result])==original


@pytest.mark.parametrize('fault',['stale','hallucinated','mixed_row','missing','wrong_unit_source',
                                  'broken_link','wrong_subject','ambiguous','partial','multiple_numbers'])
def test_require_supported_source_and_complete_role(fault):
    schema,source,bindings,result = example()
    plan = compile_projection(schema,'Club',['seats'])
    if fault=='stale':
        schema['constraints']=[]
    elif fault=='hallucinated':
        result['club_ground']['seats']='5000'
    elif fault=='mixed_row':
        source['table']['cells'][0]['row']=2
    elif fault=='missing':
        del result['club_ground']['venue_name']
    elif fault=='wrong_unit_source':
        del bindings['seats']['count_unit']
    elif fault=='broken_link':
        source['paragraphs'][0]['linked_cells']=[]
    elif fault=='wrong_subject':
        source['table']['cells'][0]['links']=['wiki']
        source['paragraphs'][0]['linked_cells'].append('c')
        bindings['seats']['via']='c'
    elif fault=='ambiguous':
        source['table']['cells'][1]['links'].append('wiki2')
    elif fault=='partial':
        result['club_name']='Re'
        bindings['clubName']['quote']='Re'
    elif fault=='multiple_numbers':
        source['paragraphs'][0]['text']='holds 4,000 or 5,000'
        bindings['seats']['quote']=source['paragraphs'][0]['text']
    with pytest.raises(ValueError):
        candidate_graph(schema,plan,source,bindings,result)


def test_compiler_refuses_ambiguous_or_unbounded_paths():
    schema,*_ = example()
    with pytest.raises(ValueError,match='unique directed'):
        compile_function(schema,dict(schema_dependencies=['clubName','venueName']))
    with pytest.raises(ValueError,match='too large'):
        compile_projection(schema,'Club',['seats'],max_calls=1)
    with pytest.raises(ValueError,match='Unknown'):
        compile_projection(schema,'Club',['invalid'])
    changed = deepcopy(schema)
    changed['classes'][0]['primary_key']=[['clubGround','venueName']]
    with pytest.raises(ValueError,match='single-hop'):
        compile_projection(changed,'Club',['seats'])
    changed = deepcopy(schema)
    changed['constraints'][0]['count']=2
    with pytest.raises(ValueError,match='Multiple'):
        compile_projection(changed,'Club',['seats'])
    schema['object_properties'].append(dict(id='venueClub',label='club',domain='Venue',range='Club'))
    with pytest.raises(ValueError,match='Cycle'):
        compile_projection(schema,'Club',['clubGround','venueClub'])


def test_no_completion_for_unknown_or_empty_person():
    assert classify_empty('captain',{})=='abstain'
    assert classify_empty('captain',dict(team_captain=dict(person_name='N/A')))=='abstain'
    assert classify_empty('sponsor',dict(team_shirt_sponsor=dict(sponsor_name='Red')))=='unsupported_prediction'


@pytest.mark.parametrize('text,value,expected',[
    ('The stadium has 9,500 seats .','9500','matched'),
    ('The roof has 4,500 spectators in the main stand .','4500','review_scope'),
    ('The stadium holds approximately 12,000 spectators .','12000','review_scope'),
    ('Opened in 1998 .','1998','review_role'),
    ('Former capacity 12,000 . Now it has 9,500 seats .','9500','review_multiple'),
    ('No figure supplied .','3000','no_unique_span'),
    ('No figure supplied .',None,'abstain')])
def test_no_pattern_passage_requires_unique_local_support(text,value,expected):
    status,hit = evidence(text,value)
    assert status==expected
    if hit:
        assert text[slice(*hit['span'])]==hit['quote']
        assert rule_only(text)==value
    else:
        assert rule_only(text) is None
