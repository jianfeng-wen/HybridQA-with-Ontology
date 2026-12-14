from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.local_alignment_v6 import align, unique_choice
from fibo_hybridqa.sequential_schema_v4 import digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from experiment_data_hybridqa_v1 import PREPARED, ROOT, read
from study_local_alignment_v6 import chronological, run


def example():
    source = dict(context_id='season',table=dict(header_rows=[0],cells=[
        dict(id='h',row=0,column=0,raw_text='Team'),
        dict(id='c',row=1,column=0,raw_text='Red',links=['wiki'])]),
        paragraphs=[dict(id='p',kind='linked_passage',wiki_id='wiki',
                         text='Red City FC plays here.',linked_cells=['c'])])
    cell = dict(source_id='c',quote='Red')
    node = dict(id='a',class_id='Club',label='Red City FC',
                evidence=[dict(source_id='p',quote='Red City FC')])
    graph = dict(context_id='season',entities=[node],object_facts=[
        dict(id='f',subject='tenure',predicate='tenureClub',object='a',evidence=[cell.copy()])])
    view = dict(context_id='season',entities=[dict(id='b',class_id='Team',label='Red',evidence=[cell])])
    return source,graph,view


def join(source,graph,view,method='checked'):
    return align(source,graph,view,'Club','Team','Team',method=method,role='tenureClub')


def test_source_anchors_and_relational_witness_are_local():
    source, graph, view = example()
    before = digest([source,graph,view])
    assert not join(source,graph,view,'cell')
    assert join(source,graph,view)=={'a':{'target':'b','cell':'c','role_facts':['f']}}
    assert digest([source,graph,view])==before
    view['context_id']='other-season'
    with pytest.raises(ValueError,match='cross-context'):
        join(source,graph,view)


def test_equal_captain_names_do_not_join_two_rows_or_seasons():
    cells = [dict(id='h',row=0,column=0,raw_text='Captain')]
    source = dict(context_id='2021',table=dict(header_rows=[0],cells=cells),paragraphs=[])
    left = dict(context_id='2021',entities=[])
    right = dict(context_id='2021',entities=[])
    for row in (1,2):
        cid = f'c{row}'
        cells.append(dict(id=cid,row=row,column=0,raw_text='Lee',links=[]))
        for graph, cls in [(left,'Player'),(right,'Person')]:
            graph['entities'].append(dict(id=cls+cid,class_id=cls,label='Lee',
                                          evidence=[dict(source_id=cid,quote='Lee')]))
    def match(method):
        return align(source,left,right,'Player','Person','Captain',method=method)
    assert not match('label')
    assert {a:v['target'] for a,v in match('cell').items()}=={
        'Playerc1':'Personc1','Playerc2':'Personc2'}
    right['context_id']='2022'
    with pytest.raises(ValueError,match='cross-context'):
        match('cell')


@pytest.mark.parametrize('fault',['one_way','multi_link','wrong_quote','partial','multi_target',
                                   'multi_source','duplicate_cell','wrong_role','conflict','type'])
def test_ambiguous_or_unsupported_joins_abstain(fault):
    source, graph, view = example()
    cell = source['table']['cells'][1]
    if fault=='one_way':
        source['paragraphs'][0]['linked_cells']=[]
    elif fault=='multi_link':
        cell['links'].append('another')
    elif fault=='wrong_quote':
        graph['entities'][0]['evidence'][0]['quote']='Red City FC plays elsewhere'
    elif fault=='partial':
        graph['entities'][0]['label']='City F'
    elif fault=='multi_target':
        view['entities'].append(dict(view['entities'][0],id='other'))
    elif fault=='multi_source':
        graph['entities'].append(dict(graph['entities'][0],id='other'))
    elif fault=='duplicate_cell':
        source['table']['cells'].append(dict(cell,id='another'))
    elif fault=='wrong_role':
        graph['object_facts'][0]['predicate']='tenureCoach'
    elif fault=='conflict':
        graph['object_facts'].append(dict(graph['object_facts'][0],id='other',object='rival'))
    elif fault=='type':
        view['entities'][0]['class_id']='Person'
    assert not join(source,graph,view)


def test_name_retrieval_withholds_current_table_and_blocks_ambiguous_names():
    assert unique_choice('Red',{'a':'red','b':'Red'},100,0) is None
    assert unique_choice('Reds',{'a':'red','b':'Reds!'},80,10) is None
    source, _, _ = example()
    other = deepcopy(source)
    other['table']['cells'][1]['links']=['wiki2']
    other['paragraphs'][0].update(wiki_id='wiki2',text='Other club')
    result = chronological([source,other,source])
    assert result['counts']=={'seen':1,'unseen':2}
    assert result['results']['exact']=={'wrong_unseen':1,'rejected_unseen':1,'missed':1}
    assert result['results']['same_text']=={'correct':1,'rejected_unseen':2}


def test_local_archive_alignment(tmp_path):
    train = ROOT/'outputs/schema_generalization_full35_test15_seed20261210_v1/train'
    if not (train/'schema_final.json').exists() or not (PREPARED/'train/sources.jsonl').exists():
        pytest.skip('Local training archive not available')
    output = tmp_path/'study'
    run(train,output)
    report = read(output/'summary.json')
    assert report['repeat_verified'] and report['stats']['rounds']==35
    assert report['tools']['29']==report['tools']['35']
    assert report['joins']['29']['checked']['counts']['supported']==16
    assert report['joins']['35']['checked']['counts']['empty']==2
    assert report['joins']['35']['checked']['counts']['supported']==10
    assert report['swaps']['35']['page']['counts']['wrong_team']==2
    controls = report['swaps']['35']['checked']['counts']
    assert controls['abstain']==2 and 'wrong_team' not in controls
    assert all(sum(m.values())==sum(report['names']['counts'].values())
               for m in report['names']['results'].values())
    with pytest.raises(FileExistsError):
        run(train,output)
