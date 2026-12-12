from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.auto_decomposition_catalog_v6 import decompose_admitted


def fixture():
    evidence={'source_id':'cell','quote':'P1 S1 C1'}
    schema={'classes':[
            {'id':'Player','parents':[],'primary_key':[['playerName']]},
            {'id':'Season','parents':[],'primary_key':[]},
            {'id':'Club','parents':[],'primary_key':[['clubName']]}],
        'object_properties':[
            {'id':'seasonPlayer','domain':'Season','range':'Player'},
            {'id':'seasonClub','domain':'Season','range':'Club'}],
        'data_properties':[
            {'id':'playerName','domain':'Player','datatype':'string'},
            {'id':'clubName','domain':'Club','datatype':'string'}],
        'constraints':[]}
    graph={'entities':[
            {'id':'p','class_id':'Player','label':'P1','evidence':[evidence]},
            {'id':'s','class_id':'Season','label':'S1','evidence':[evidence]},
            {'id':'c','class_id':'Club','label':'C1','evidence':[evidence]}],
        'object_facts':[
            {'id':'osp','subject':'s','predicate':'seasonPlayer','object':'p','evidence':[evidence]},
            {'id':'osc','subject':'s','predicate':'seasonClub','object':'c','evidence':[evidence]}],
        'data_facts':[
            {'id':'dp','subject':'p','predicate':'playerName','value':'P1','unit':None,'evidence':[evidence]},
            {'id':'dc','subject':'c','predicate':'clubName','value':'C1','unit':None,'evidence':[evidence]}],
        'issues':[]}
    function={'id':'club_by_player','label':'Club by player','description':'Find club.',
        'evidence':[evidence],
        'parameters':[{'name':'player_name','kind':'string','class_id':None,'property_id':None,
            'description':'player','required':True,'default':None,'nullable':False,
            'slot':{'type':'string','description':'player','enum':None},'resolver':None}],
        'steps':[
            {'id':'player','operator':'lookup_entities','arguments':{'entity_types':['Player'],
             'property_filters':{'playerName':{'$param':'player_name'}}},'parameter':None,'expression':None},
            {'id':'player_ids','operator':'select_ids','arguments':{'items':{'$step':'player'}},
             'parameter':None,'expression':None},
            {'id':'seasons','operator':'traverse_relations','arguments':{'start_entity_ids':{'$step':'player_ids'},
             'relation_types':['seasonPlayer'],'direction':'incoming','include_starting_entities':False},
             'parameter':None,'expression':None},
            {'id':'season_ids','operator':'select_ids','arguments':{'items':{'$step':'seasons'}},
             'parameter':None,'expression':None},
            {'id':'clubs','operator':'traverse_relations','arguments':{'start_entity_ids':{'$step':'season_ids'},
             'relation_types':['seasonClub'],'direction':'outgoing','include_starting_entities':False},
             'parameter':None,'expression':None},
            {'id':'names','operator':'column_values','arguments':{'items':{'$step':'clubs'},'field':'clubName'},
             'parameter':None,'expression':None}],
        'output_step':'names','output_kind':'list','answer_ready':True,
        'semantic_task':'lookup','schema_dependencies':['Player','Season','Club','seasonPlayer','seasonClub','clubName']}
    record={'function_id':function['id'],'arguments':{'player_name':'P1'},
        'definition_sha256':s.digest(function),'status':'passed','expectation':'nonempty',
        'result':{'value':['C1']}}
    return schema,graph,function,record


def test_admitted_long_pipeline_is_replaced_by_records_helper_and_downstream():
    schema,graph,function,record=fixture()
    available,records,report=decompose_admitted([function],[record],schema,graph,
        {'cell':'P1 S1 C1'},None,'Find club for P1',None)
    ids={fn['id'] for fn in available}
    assert function['id'] not in ids and len(ids)==2
    assert report['decomposed_count']==1
    assert any(fn['output_kind']=='records' for fn in available)
    assert len([row for row in records if row['status']=='passed'])==2
