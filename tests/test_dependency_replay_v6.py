from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.dependency_replay_v6 import Replay, explicit_graph, materialize
from fibo_hybridqa.sequential_schema_v4 import digest
from test_auto_decomposition_catalog_v6 import fixture

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from study_dependency_replay_v6 import check, deletion_sweep, fill_gap, interventions
from experiment_data_hybridqa_v1 import ROOT, read


def step(replay,schema,graph,functions,call):
    contexts = {1:(graph,[call])}
    before = digest([schema,graph,functions,call])
    update = replay.advance(schema,functions,contexts)
    oracle = Replay()
    oracle.advance(schema,functions,contexts,full=True)
    check(replay,oracle)
    assert before==digest([schema,graph,functions,call])
    return update,replay.receipts[1,0]['result']


def test_retract_restore_alternate_and_withdraw_evidence():
    sc,g,fn,call = fixture()
    replay = Replay()
    first = dict(sc['object_properties'][1],id='roleA',superproperties=['seasonClub'])
    second = dict(first,id='roleB')
    sc['object_properties'].extend([first,second])
    g['object_facts'][1]['predicate']='roleA'
    _,original = step(replay,sc,g,[fn],call)
    assert original['status']=='ok'
    ready = replay.graphs[1]['graph']
    assert explicit_graph(ready)==explicit_graph(g)
    with pytest.raises(ValueError,match='explicit_graph'):
        materialize(sc,ready)
    with pytest.raises(ValueError,match='derivation'):
        explicit_graph(dict(ready,axiom_derivations=[]))
    first['superproperties']=[]
    _,empty = step(replay,sc,g,[fn],call)
    assert empty['status']=='empty'
    first['superproperties']=['seasonClub']
    _,restored = step(replay,sc,g,[fn],call)
    assert restored==original
    extra = dict(g['object_facts'][1],id='extra',predicate='roleB')
    g['object_facts'].append(extra)
    step(replay,sc,g,[fn],call)
    del g['object_facts'][1]
    _,other = step(replay,sc,g,[fn],call)
    assert other['value']==original['value'] and other['evidence']!=original['evidence']
    extra['evidence']=[]
    _,withdrawn = step(replay,sc,g,[fn],call)
    assert withdrawn['status']=='review_evidence' and 'extra' in withdrawn['unsupported']


def test_scope_cutoff_primary_key_and_new_inverse():
    sc,g,fn,call = fixture()
    replay = Replay()
    step(replay,sc,g,[fn],call)
    sc['classes'].append(dict(id='Unused',parents=[],primary_key=[]))
    result,_ = step(replay,sc,g,[fn],call)
    assert not result['builds'] and not result['events']
    sc['constraints'].append(dict(id='oneClub',class_id='Season',property_id='seasonClub',
                                  kind='exact_cardinality',count=1))
    result,_ = step(replay,sc,g,[fn],call)
    assert result['builds'] and not result['events']
    sc['constraints'][0]['count']=2
    result,_ = step(replay,sc,g,[fn],call)
    assert result['builds'][0]['diagnostics']['constraint_issues']==['oneClub']
    sc['classes'][0]['primary_key']=[]
    result,_ = step(replay,sc,g,[fn],call)
    assert not result['builds'][0]['changed']
    assert 'S_graph' in result['events'][0]['reasons']
    sc['object_properties'].append(dict(id='clubSeason',domain='Club',range='Season',
                                        inverse_properties=['seasonClub']))
    result,_ = step(replay,sc,g,[fn],call)
    assert result['builds'][0]['changed']
    assert any(r['predicate']=='clubSeason' for r in replay.graphs[1]['graph']['object_facts'])


def test_argument_definition_and_missing_function():
    sc,g,fn,call = fixture()
    replay = Replay()
    step(replay,sc,g,[fn],call)
    fn['steps'][4]['arguments']['direction']='incoming'
    result,receipt = step(replay,sc,g,[fn],call)
    assert result['events'][0]['reasons']==['F'] and receipt['status']=='empty'
    call['arguments']['player_name']='other'
    result,_ = step(replay,sc,g,[fn],call)
    assert result['events'][0]['reasons']==['call']
    _,receipt = step(replay,sc,g,[],call)
    assert receipt['status']=='missing_function'
    with pytest.raises(ValueError,match='Ambiguous'):
        replay.advance(sc,[fn,fn],{})
    with pytest.raises(ValueError,match='Migration'):
        replay.advance(dict(sc,object_properties=[]),[],{1:(g,[])})


def test_positive_fixture_chosen_on_prior_graph_before_lost_support():
    sc,g,fn,call = fixture()
    old = Replay()
    old.advance(sc,[fn],{1:(g,[])})
    g['object_facts'].pop()
    new = Replay()
    new.advance(sc,[fn],{1:(g,[])})
    result = fill_gap(fn['id'],sc,[fn],old.graphs,sc,[fn],new.graphs)
    assert result['before']=='ok' and result['after']=='empty'
    assert result['arguments_sha256']==digest(call['arguments'])


def test_deletion_sweep_uses_distinct_calls_and_indirect_predicates():
    sc,g,fn,call = fixture()
    sc['object_properties'].append(dict(sc['object_properties'][1],id='role',superproperties=['seasonClub']))
    g['object_facts'][1]['predicate']='role'
    before = digest(g)
    cases = deletion_sweep(1,sc,[fn],g,[call,call])
    assert digest(g)==before
    assert [case['predicate'] for case in cases]==['role','seasonPlayer']
    assert all(c['reran'] and c['value_changed'] and c['after']=='empty' for c in cases)
    assert not cases[0]['direct_hit']


def test_archived_match_counterfactuals():
    folder = ROOT/'outputs/schema_generalization_full35_test15_seed20261210_v1/train/questions/018'
    if not (folder/'graph_adopted.json').exists():
        pytest.skip('Local archive unavailable')
    report = interventions(read(folder/'schema_adopted.json'), read(folder/'functions_adopted.json'),
                           explicit_graph(read(folder/'graph_adopted.json')),read(folder/'new_probes.json')[0])
    retract = report['retract_rule']
    assert retract['append_only_keeps_old_value'] and not retract['edge_in_returned_support']
    assert retract['after']=='empty' and report['insert_into_empty']['after']=='ok'
    assert report['withdraw_evidence']['after']=='review_evidence'
    assert report['alternate_derivation']['effect']=='evidence'
    assert report['edit_function']['effect']=='value'
    assert report['drop_function']['after']=='missing_function'
    assert report['no_change']['executed']==0
