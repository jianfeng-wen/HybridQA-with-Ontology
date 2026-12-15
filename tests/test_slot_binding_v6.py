from copy import deepcopy

import pytest

from fibo_hybridqa.slot_binding_v6 import ColumnIndex, function_plans, narrower, table_graph
from fibo_hybridqa.spires_v6 import candidate_graph, compile_projection
from fibo_hybridqa.sequential_schema_v4 import digest


def source(key='other',labels=('Producer','Title','Director')):
    data = {'Director':'Dana','Title':'A Story','Producer':'Ali','Location':'Boston'}
    cells = []
    for col,label in enumerate(labels):
        for row,text in enumerate([label,data[label]]):
            cells.append(dict(id=f'{key}:{row}:{col}',column=col,row=row,raw_text=text,links=[]))
    return dict(context_id=key,table=dict(url='https://example.org/wiki/'+key,
                cells=cells,header_rows=[0]),paragraphs=[])


def example():
    def ref(row,col,text):
        return dict(source_id=f'prior:{row}:{col}',quote=text)
    sc = dict(classes=[dict(id='Film',primary_key=[['title']],parents=[]),
                       dict(id='Person',primary_key=[['personName']],parents=[])],
              object_properties=[dict(id='filmDirector',domain='Film',range='Person',label='film director',
                                  evidence=[ref(0,2,'Director')])],
              data_properties=[dict(id='title',domain='Film',label='title',datatype='string'),
                               dict(id='personName',domain='Person',label='person name',datatype='string')],
              constraints=[])
    g = dict(context_id='prior',entities=[
        dict(id='film',class_id='Film',evidence=[ref(1,1,'A Story')]),
        dict(id='d',class_id='Person',evidence=[ref(1,2,'Dana')])],
        object_facts=[dict(id='edge',subject='film',object='d',predicate='filmDirector',
                           evidence=[ref(1,2,'Dana')])],
        data_facts=[dict(id='name',predicate='title',evidence=[ref(1,1,'A Story')]),
                    dict(id='p',predicate='personName',evidence=[ref(1,0,'Ali')]),
                    dict(id='n',predicate='personName',evidence=[ref(1,2,'Dana')])])
    plan = compile_projection(sc,'Film',['filmDirector'])
    return sc,source('prior'),g,plan


def test_correct_role_beats_noisy_person_alias_and_survives_reordering():
    sc,train,g,plan = example()
    target = source(labels=('Director','Producer','Title'))
    original = digest([sc,train,g,target])
    index = ColumnIndex(sc,[(train,g)])
    assert index.bind(plan,target,'history')['status']=='ambiguous'
    result = index.bind(plan,target)
    assert result['columns']=={'title':2,'personName':0}
    row, = index.fill_rows(plan,result,target)
    assert row['candidate']=={'title':'A Story','film_director':{'person_name':'Dana'}}
    graph = candidate_graph(sc,plan,target,row['bindings'],row['candidate'])
    merged = table_graph(sc,target,[graph,graph])
    assert len(merged['entities'])==2 and len(merged['object_facts'])==1
    assert digest([sc,train,g,target])==original
    with pytest.raises(ValueError,match='Stale'):
        list(index.fill_rows(plan,result,source()))
    with pytest.raises(ValueError,match='training page'):
        index.bind(plan,dict(train,context_id='renamed'))


@pytest.mark.parametrize('problem',['duplicate','missing','ambiguous_type','no_edge','wrong_row','wrong_target'])
def test_fail_closed_for_unsupported_columns(problem):
    sc,train,g,plan = example()
    target = source()
    if problem=='duplicate':
        target = source(labels=('Director','Director','Title'))
    elif problem=='missing':
        target = source(labels=('Producer','Title'))
    elif problem=='ambiguous_type':
        sc['object_properties'].append(dict(id='other',domain='Film',range='Company',label='org'))
        g['object_facts'].append(dict(g['object_facts'][0],id='also',predicate='other'))
        plan = compile_projection(sc,'Film',['filmDirector'])
    elif problem=='no_edge':
        g['object_facts']=[]
    elif problem=='wrong_row':
        next(c for c in train['table']['cells'] if c['id']=='prior:1:1')['row']=2
    elif problem=='wrong_target':
        g['entities'][1]['class_id']='Other'
    index = ColumnIndex(sc,[(train,g)])
    decision = index.bind(plan,target)
    assert not decision['columns'] and decision['status']!='bound'
    assert not list(index.fill_rows(plan,decision,target))


def test_retracted_witness_and_baseline_cannot_authorize_a_previously_bound_plan():
    sc,train,g,plan = example()
    target = source()
    old = ColumnIndex(sc,[(train,g)])
    decision = old.bind(plan,target)
    current = ColumnIndex(sc,[(train,dict(g,object_facts=[]))])
    assert current.bind(plan,target)['status']=='no_row_witness'
    for proposal in [decision,current.bind(plan,target,'schema')]:
        assert proposal['status']=='bound'
        with pytest.raises(ValueError,match='Stale'):
            list(current.fill_rows(plan,proposal,target))


def test_single_role_projection_does_not_merge_two_people_or_invent_missing_values():
    sc,train,g,plan = example()
    target = source()
    index = ColumnIndex(sc,[(train,g)])
    decision = index.bind(plan,target)
    cell = next(c for c in target['table']['cells'] if c['id']=='other:1:2')
    for value,status in [('None','missing_value'),('?','missing_value'),('Dana / Mark','review_compound')]:
        cell['raw_text'] = value
        assert next(index.fill_rows(plan,decision,target))['status']==status
    cell.update(raw_text='Dana',links=['a','b'])
    assert next(index.fill_rows(plan,decision,target))['status']=='multiple_links'


def test_label_evidence_and_full_library_compilation():
    sc,train,g,plan = example()
    functions = [dict(id='f',schema_dependencies=['filmDirector']),
                 dict(id='bad',schema_dependencies=['unknown'])]
    plans,excluded = function_plans(sc,functions)
    assert plans=={'f':plan} and list(excluded)==['bad']
    with pytest.raises(ValueError,match='Duplicate'):
        function_plans(sc,functions*2)
    test = source()
    graph = deepcopy(g)
    graph['context_id']='other'
    graph['object_facts'][0]['evidence']=[dict(source_id='other:1:0',quote='Ali')]
    conflict, = ColumnIndex(sc,[(train,g)]).conflicts(plan,test,graph)
    assert conflict['cited']==['producer'] and conflict['fact']=='edge'


def test_narrowing_keeps_the_role_and_only_removes_nonkey_attributes():
    sc,_,_,_ = example()
    sc['data_properties'].append(dict(id='premiere',label='release date',domain='Film',datatype='date'))
    wide = compile_projection(sc,'Film',['filmDirector','premiere'])
    small = compile_projection(sc,'Film',['filmDirector'])
    wrong = compile_projection(sc,'Film',['title'])
    catalog = dict(valid=small,unchanged=wide,wrong=wrong,stale=dict(small,schema_sha256='old'))
    assert narrower(wide,catalog)=={'valid':small}


def test_table_graph_does_not_collapse_a_name_with_conflicting_pages():
    sc,train,g,plan = example()
    target = source()
    cells = target['table']['cells']
    cells.extend([dict(c,id=c['id']+'-two',row=2) for c in cells if c['row']])
    for cell in cells:
        if cell['row'] and cell['column']==2:
            cell['links']=[str(cell['row'])]
        if cell['row']==2 and cell['column']==1:
            cell['raw_text']='Other film'
    index = ColumnIndex(sc,[(train,g)])
    decision = index.bind(plan,target)
    parts = [candidate_graph(sc,plan,target,r['bindings'],r['candidate'])
             for r in index.fill_rows(plan,decision,target)]
    with pytest.raises(ValueError,match='multiple pages'):
        table_graph(sc,target,parts)
