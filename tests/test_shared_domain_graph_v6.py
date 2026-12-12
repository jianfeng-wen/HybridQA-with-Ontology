from fibo_hybridqa.shared_domain_graph_v6 import build_shared_graph


def test_shared_graph_merges_class_keys_but_scopes_associations():
    schema={'classes':[
            {'id':'Club','parents':[],'primary_key':[['clubName']]},
            {'id':'Season','parents':[],'primary_key':[]},
            {'id':'Title','parents':[],'primary_key':[['titleClub'],['titleSeason']]}],
        'object_properties':[{'id':'titleClub','domain':'Title','range':'Club'},
            {'id':'titleSeason','domain':'Title','range':'Season'}],
        'data_properties':[{'id':'clubName','domain':'Club','datatype':'string'}],
        'constraints':[]}
    evidence1={'source_id':'a','quote':'Club A'}
    evidence2={'source_id':'b','quote':'Club A'}
    def graph(prefix,evidence):
        return {'entities':[
                {'id':prefix+'c','class_id':'Club','label':'Club A','evidence':[evidence]},
                {'id':prefix+'s','class_id':'Season','label':'2000','evidence':[evidence]},
                {'id':prefix+'t','class_id':'Title','label':'Title 1','evidence':[evidence]}],
            'data_facts':[{'id':prefix+'d','subject':prefix+'c',
                'predicate':'clubName','value':'Club A','unit':None,'evidence':[evidence]}],
            'object_facts':[{'id':prefix+'o','subject':prefix+'t',
                'predicate':'titleClub','object':prefix+'c','evidence':[evidence]},
                {'id':prefix+'q','subject':prefix+'t',
                'predicate':'titleSeason','object':prefix+'s','evidence':[evidence]}],
            'issues':[]}
    graph,report=build_shared_graph(schema,{'a':graph('a',evidence1),'b':graph('b',evidence2)})
    clubs=[row for row in graph['entities'] if row['class_id']=='Club']
    titles=[row for row in graph['entities'] if row['class_id']=='Title']
    assert len(clubs)==1 and len(titles)==2
    assert report['merged_entity_occurrences']==2
    assert len(graph['data_facts'])==1 and len(graph['object_facts'])==4
