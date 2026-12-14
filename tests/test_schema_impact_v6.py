from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.schema_impact_v6 import ImpactIndex, ImpactObserver, diagnose, key_challenge
from fibo_hybridqa.sequential_schema_v4 import digest, save

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from replay_schema_impact_v6 import pair_columns, run
from experiment_data_hybridqa_v1 import ROOT, PREPARED, read


def fixture():
    source = dict(context_id='film',table=dict(header_rows=[0],cells=[
        dict(id='h1',row=0,column=0,raw_text='Title'),
        dict(id='h2',row=0,column=1,raw_text='Director'),
        dict(id='c',row=1,column=1,raw_text='Sam Lee',links=[])]),paragraphs=[])
    graph = dict(entities=[dict(id='p',class_id='Human',label='Sam Lee',
                                evidence=[dict(source_id='c',quote='Sam Lee')])],
                 object_facts=[],data_facts=[])
    prior = dict(classes=[dict(id='Human',parents=[],primary_key=[])],object_properties=[],
                 data_properties=[],constraints=[])
    schema = deepcopy(prior)
    schema['classes'].append(dict(id='Film',primary_key=[['name']],parents=[]))
    schema['object_properties'].append(dict(id='director',domain='Film',range='Human',
        evidence=[dict(source_id='foreign:cell:0:4',quote='Director')]))
    schema['data_properties'].append(dict(id='name',domain='Film',datatype='string',
        evidence=[dict(source_id='foreign:cell:0:2',quote='Title')]))
    return source, graph, prior, schema


def test_trigger_depends_on_evidence_not_round_or_domain_specific_names():
    source, graph, prior, schema = fixture()
    issues = diagnose(prior, source, graph)
    assert [r['kind'] for r in issues]==['ISOLATED_ENTITY']
    router = ImpactIndex()
    router.advance(prior)
    router.register(92,source,graph,issues)
    assert 'Sam Lee' not in str(router.history[92][0])
    assert not router.advance(prior,compare=True)['selected']
    match, = router.advance(schema,compare=True)['selected']
    assert match['origin']==92 and match['issue_ids']==[issues[0]['id']]
    assert not router.advance(deepcopy(schema),compare=True)['selected']
    with pytest.raises(ValueError,match='Repeated'):
        router.register(92,source,graph,issues)


def test_failed_observation_stops_reporting_without_touching_checkpoints(tmp_path, capsys):
    source, graph, prior, _ = fixture()
    graph.update(context_id='film',schema_sha256=digest(prior))
    receipt = dict(sequence=1,context_id='film',adopted_schema_sha256=digest(prior),
                   adopted_functions_sha256=digest([]))
    for name, value in [('schema_adopted',prior),('functions_adopted',[]),
                        ('graph_adopted',graph),('result',receipt)]:
        save(tmp_path/(name+'.json'),value)
    dest = tmp_path/'reports'
    observer = ImpactObserver(dest)
    observer.observe(tmp_path,1,source)
    path = dest/'001.json'
    assert read(path)['issues'][0]['kind']=='ISOLATED_ENTITY'
    path.write_text('{}',encoding='utf-8')
    restored = ImpactObserver(dest)
    restored.observe(tmp_path,1,source)
    restored.observe(tmp_path,2,source)
    assert restored.failed_at==1 and read(path)=={} and not (dest/'002.json').exists()
    assert read(tmp_path/'result.json')==receipt
    assert 'differs from saved report' in capsys.readouterr().err
    save(tmp_path/'functions_adopted.json',[{'id':'changed'}])
    for archived in (False,True):
        observer = ImpactObserver(dest,archived=archived)
        observer.observe(tmp_path,1,source)
        assert observer.failed_at==1 and 'differs from receipt' in capsys.readouterr().err


@pytest.mark.parametrize('fault',['same_origin','unrelated_column','missing_key','different_tables',
                                  'ambiguous_header','no_issue','already_available'])
def test_selection_rejects_nonactionable_deltas(fault):
    source, graph, prior, schema = fixture()
    issues = diagnose(prior,source,graph)
    if fault=='same_origin':
        for p in schema['object_properties']+schema['data_properties']:
            ref=p['evidence'][0]
            ref['source_id']=ref['source_id'].replace('foreign','film')
    elif fault=='unrelated_column':
        issues[0]['columns']=[0]
    elif fault=='missing_key':
        schema['classes'][-1]['primary_key'].append(['year'])
    elif fault=='different_tables':
        schema['object_properties'][0]['evidence'][0]['source_id']='elsewhere:cell:0:1'
    elif fault=='ambiguous_header':
        source['table']['cells'].append(dict(id='extra',row=0,column=3,raw_text='DIRECTOR'))
    elif fault=='no_issue':
        issues=[]
    elif fault=='already_available':
        prior=deepcopy(schema)
        schema['classes'][-1]['description']='Metadata change only'
    router=ImpactIndex()
    router.advance(prior)
    router.register(1,source,graph,issues)
    assert not router.advance(schema,compare=True)['selected']


def test_signature_guard_and_synthetic_collision_never_mutate_history():
    source, _, _, old = fixture()
    old['classes'][-1]['primary_key'].append(['director'])
    new=deepcopy(old)
    new['classes'][-1]['primary_key']=[['name']]
    graph = dict(entities=[dict(id=i,class_id='Film') for i in ('one','two')],
        data_facts=[dict(subject=i,predicate='name',value=i) for i in ('one','two')],
        object_facts=[dict(subject=i,predicate='director',object='p'+i) for i in ('one','two')])
    before=digest(graph)
    router=ImpactIndex()
    router.advance(old)
    router.register(3,source,graph,[])
    assert router.advance(new,compare=True)['migration_review']==[3]
    test=key_challenge(old,new,graph,'Film')
    assert test['synthetic'] and not test['old_collision'] and test['new_collision']
    assert digest(graph)==before


def test_pair_view_rejects_ambiguous_teams_and_multi_link_cells():
    source, _, _, _=fixture()
    cells = source['table']['cells']
    cells[0]['raw_text']='Team'
    cells[1]['raw_text']='Captain'
    cells.append(dict(id='a',row=1,column=0,raw_text='Blue',links=[]))
    cells[2]['links']=['one','two']
    with pytest.raises(ValueError,match='Ambiguous'):
        list(pair_columns(source))
    cells[2]['links']=[]
    cells.extend([dict(c,id=c['id']+'2',row=2) for c in cells if c['row']==1])
    with pytest.raises(ValueError,match='Ambiguous'):
        list(pair_columns(source))


def test_local_chronological_replay(tmp_path):
    train=ROOT/'outputs/schema_generalization_full35_test15_seed20261210_v1/train'
    if not (train/'schema_final.json').exists() or not (PREPARED/'train/sources.jsonl').exists():
        pytest.skip('Local training archive not available')
    output=tmp_path/'impact'
    run(train,output)
    report=read(output/'summary.json')
    assert report['routing_equals_exhaustive'] and report['counts']['prior_pairs']==595
    assert report['counts']['header_pairs'] < 595 and report['counts']['old_graph_pairs']==3
    assert [(r['origin'],r['sequence'],r['supported_before'],r['supported_after'])
            for r in report['trials']]==[(4,7,0,5),(29,34,0,16)]
    assert report['signature_reviews'][0]['synthetic_controls'][0]['new_collision']
    transfer,=report['later_view_tool_checks']
    assert transfer['tool_hash']==report['trials'][1]['tool_hash']
    assert all(transfer['controls'][k] for k in ('removed_abstains','swapped_returns_other','swapped_detected'))
    assert len(transfer['checks'])==12 and all(r['ok'] for r in transfer['checks'])
    assert sum(not r['expected'] for r in transfer['checks'])==2
    assert sum(len(r['prior_calls']) for r in report['trials'])==6
    for r in report['trials']:
        assert all(x['equal'] and x['supported'] for x in r['prior_calls'])
    with pytest.raises(FileExistsError):
        run(train,output)
