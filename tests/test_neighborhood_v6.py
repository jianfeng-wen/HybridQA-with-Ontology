from fibo_hybridqa.neighborhood_v6 import Neighborhood


def test_first_empty_hop_uses_actual_anchor_and_deduplicates():
    edge=dict(subject='hidden',predicate='fromClub',object='a')
    h=Neighborhood(dict(entities=[dict(id='a',class_id='Club'),dict(id='hidden',class_id='Move'),
                                  dict(id='b',class_id='Town')],
                        object_facts=[edge,edge,dict(subject='a',predicate='inTown',object='b')]))
    fn=dict(steps=[dict(id='bad',arguments=dict(start_entity_ids={'$step':'ids'},
                     relation_types=['other'],direction='incoming'))])
    trace=[dict(step_id='lookup',operator='lookup_entities',value={'entities':[{'id':'a'}]}),
           dict(step_id='ids',operator='select_ids',value=['a']),
           dict(step_id='bad',operator='traverse_relations',value={'entities':[]})]
    h.observe(fn,{},trace)
    result=h.observe(fn,{},trace)
    assert result['nodes'][0]['relations']==[['incoming','fromClub','Move',1],['outgoing','inTown','Town',1]]
    assert 'hidden' not in str(result)
    assert len(result['failed_traversals'])==1
    assert result['failed_traversals'][0]['starts']==['a']


def test_unobserved_ids_do_not_unlock_graph():
    h=Neighborhood(dict(entities=[dict(id='a',class_id='Club')],object_facts=[]))
    fn=dict(steps=[dict(id='t',arguments=dict(start_entity_ids=['a']))])
    h.observe(fn,{},[dict(step_id='t',operator='traverse_relations',value={'entities':[]})])
    assert not h.current and not h.failed
