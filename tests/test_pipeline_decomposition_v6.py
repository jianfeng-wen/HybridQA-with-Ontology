from fibo_hybridqa.pipeline_decomposition_v6 import split_pipeline


def test_split_pipeline_creates_records_helper_and_downstream_records_consumer():
    evidence=[{'source_id':'cell','quote':'test'}]
    schema={'classes':[{'id':'Player'},{'id':'Season'},{'id':'Club'}],
        'object_properties':[{'id':'seasonPlayer','domain':'Season','range':'Player'},
                             {'id':'seasonClub','domain':'Season','range':'Club'}],
        'data_properties':[{'id':'clubName','domain':'Club','datatype':'string'}]}
    fn={'id':'home_club','label':'Home club','description':'Player season club.',
        'evidence':evidence,'parameters':[{'name':'player_name','kind':'string','slot':{'type':'string'}}],
        'steps':[
            {'id':'player','operator':'lookup_entities','arguments':{'entity_types':['Player'],
                'name_query':{'$param':'player_name'}}},
            {'id':'player_ids','operator':'select_ids','arguments':{'items':{'$step':'player'}}},
            {'id':'seasons','operator':'traverse_relations','arguments':{
                'start_entity_ids':{'$step':'player_ids'},'relation_types':['seasonPlayer'],
                'direction':'incoming','include_starting_entities':False}},
            {'id':'season_ids','operator':'select_ids','arguments':{'items':{'$step':'seasons'}}},
            {'id':'clubs','operator':'traverse_relations','arguments':{
                'start_entity_ids':{'$step':'season_ids'},'relation_types':['seasonClub'],
                'direction':'outgoing','include_starting_entities':False}},
            {'id':'names','operator':'column_values','arguments':{
                'items':{'$step':'clubs'},'field':'clubName'}}],
        'output_step':'names','output_kind':'list','answer_ready':True,
        'semantic_task':'lookup','schema_dependencies':['Player','Season','Club','seasonPlayer','seasonClub']}
    helper,downstream=split_pipeline(fn,'seasons','player_season_records','clubs_from_records',schema)
    assert helper['output_kind']=='records' and helper['answer_ready'] is False
    assert helper['output_step']=='seasons'
    assert downstream['parameters'][0]['kind']=='entity_records'
    assert downstream['parameters'][0]['class_id']=='Season'
    assert downstream['steps'][0]['operator']=='select_ids'
    assert downstream['steps'][0]['arguments']['items']=={'$param':'input_records'}
    assert downstream['steps'][1]['arguments']['start_entity_ids']=={'$step':'season_ids'}
