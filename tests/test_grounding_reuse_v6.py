from fibo_hybridqa.grounding_reuse_v6 import compatible,probe_arguments


def test_reuse_probe_derives_string_and_number_parameters():
    schema={'classes':[{'id':'Player','parents':[]},{'id':'Record','parents':[]}],
        'object_properties':[],'data_properties':[{'id':'seasonYear','domain':'Record'}]}
    graph={'entities':[{'id':'p1','class_id':'Player','label':'A Player'}],
        'object_facts':[],'data_facts':[{'id':'d1','subject':'r1','predicate':'seasonYear',
            'value':'1973','unit':{'kind':'scalar','unit':'scalar','multiplier':'1','evidence':[]}}]}
    fn={'parameters':[{'name':'player_name','kind':'string'},{'name':'season_year','kind':'number'}],
        'steps':[{'operator':'lookup_entities','arguments':{'entity_types':['Player'],
            'name_query':{'$param':'player_name'}}},
            {'operator':'filter_numeric','arguments':{'conditions':[
                {'field':'seasonYear','equals':{'$param':'season_year'}}]}}],
        'schema_dependencies':['Player','seasonYear']}
    assert compatible(fn,schema)
    assert probe_arguments(fn,graph,schema)=={'player_name':'A Player','season_year':1973}
