import pytest
from fibo_hybridqa import paper_function_agent_v6 as agent


def test_mixed_result_chain(monkeypatch,tmp_path):
    replies=iter([
        dict(action='call_function',function_id='clubs'),
        dict(action='run_program',parameters=[dict(name='rows',kind='entity_records',
             class_id='Club',description='clubs')],arguments={'rows':{'$result':'result1'}},
             steps=[dict(id='names',operator='column_values',arguments={'items':{'$param':'rows'},'field':'name'})]),
        dict(action='finish',result_id='result2')])
    monkeypatch.setattr(agent.s,'invoke',lambda *a:(next(replies,dict(action='abstain')),'key'))
    monkeypatch.setattr(agent,'function_spec',lambda f:f)
    monkeypatch.setattr(agent,'schema_view',lambda s:s)
    monkeypatch.setattr(agent,'extract_arguments',lambda *a:({},{}))
    def execute(fn,args,*a):
        if fn['id']=='clubs':
            value=[dict(id='c',type='Club',properties={'name':'City'})]
        else:
            value=[r['properties']['name'] for r in args['rows']]
        return dict(value=value,kind=fn['output_kind'],fact_ids=['source'],function_id=fn['id'],trace=[])
    monkeypatch.setattr(agent,'run_function',execute)
    library=[dict(id='clubs',parameters=[],output_kind='records')]
    trace=agent.run_agent(None,'','Which club?',{'classes':[{'id':'Club','parents':[]}]},dict(entities=[dict(id='c',class_id='Club')]),
                          tmp_path,functions=library,mode='hybrid')
    assert trace['answer']['value']==['City'] and trace['support']==['source']
    assert len(library)==1


@pytest.mark.parametrize('op,args',[
    ('lookup_entities',{'entity_ids':['fake']}),
    ('column_values',{'items':[{'name':'fake'}],'field':'name'}),
    ('project_properties',{'entities':{'$step':'a'},'property_names':['name'],'missing_value':'fake'}),
    ('lookup_fact',{})])
def test_reject_untrusted_inputs(op,args):
    action=agent.ProgramAction(action='run_program',steps=[dict(id='x',operator=op,arguments=args)])
    with pytest.raises(ValueError):
        agent.temporary_program(action,{})


def test_operators_hide_catalog(monkeypatch,tmp_path):
    def invoke(client,prompt,payload,*a):
        assert payload['functions']==[] and len(payload['operators'])==8
        return {'action':'abstain'},'key'
    monkeypatch.setattr(agent.s,'invoke',invoke)
    monkeypatch.setattr(agent,'schema_view',lambda s:s)
    assert agent.run_agent(None,'','?',{},{},tmp_path,functions=[{'id':'hidden'}],
                           mode='operators')['abstained']


@pytest.mark.parametrize('field',[{}, {'field':'id'}])
def test_wire_all_ids(field):
    action=agent.ProgramAction(action='run_program',output_kind='records',steps=[
        dict(id='a',operator='lookup_entities',arguments={}),
        dict(id='b',operator='traverse_relations',arguments={
            'start_entity_ids':{'$step':'a','path':['entities'],**field}})])
    steps=agent.temporary_program(action,{})['steps']
    assert steps[1]['operator']=='select_ids'
    assert steps[2]['arguments']['start_entity_ids']=={'$step':steps[1]['id']}
    assert len(action.steps)==2


def test_scoped_events_require_all_components():
    from fibo_hybridqa.event_scope_v6 import validate_scopes
    event=dict(event_class='Event',owner='owner',time='date',qualifier='role')
    cls=dict(id='Event',primary_key=[['owner']])
    schema=dict(classes=[cls],object_properties=[dict(id='owner',domain='Event')],
                data_properties=[dict(id=k,domain='Event') for k in ('date','role')])
    with pytest.raises(ValueError):
        validate_scopes(schema,[event])
    cls['primary_key'] += [['date'],['role']]
    validate_scopes(schema,[event])
    with pytest.raises(ValueError):
        validate_scopes(schema,[dict(event,qualifier='date')])


def test_projection_keeps_all_compatible_rows_including_missing():
    from fibo_hybridqa.oak_runtime_v6 import typed_projection_inputs
    schema=dict(classes=[dict(id='Kit',parents=[]),dict(id='Away',parents=['Kit']),
                         dict(id='Town',parents=[])],data_properties=[dict(id='colour',domain='Kit')])
    rows=[dict(type='Town'),dict(type='Away',colour='red'),dict(type='Kit'),dict(type='Kit',colour='blue')]
    args=dict(entities=rows,property_names=['colour'])
    typed_projection_inputs(args,'project_properties',schema,[])
    assert args['entities']==rows[1:]


@pytest.mark.parametrize('explicit',[True,False,None])
def test_traversal_start_default(explicit):
    args={'start_entity_ids':{'$step':'ids'}}
    if explicit is not None:
        args['include_starting_entities']=explicit
    action=agent.ProgramAction(action='run_program',output_kind='records',steps=[
        dict(id='a',operator='lookup_entities',arguments={}),
        dict(id='ids',operator='select_ids',arguments={'items':{'$step':'a'}}),
        dict(id='b',operator='traverse_relations',arguments=args)])
    fn=agent.temporary_program(action,{})
    assert fn['steps'][-1]['arguments']['include_starting_entities'] is bool(explicit)


def test_date_scope_detection_is_source_bound():
    from fibo_hybridqa.event_scope_v6 import repeated_date_clauses
    src={'paragraphs':[dict(id='p',text='Established on 1 May 2001 as a school, and on 2 June 2004 as a college.')]}
    assert len(repeated_date_clauses('Which school on 1 May 2001?',src))==1
    assert not repeated_date_clauses('Which school on 2 May 2001?',src)
    src['paragraphs'][0]['text']='Established on 1 May 2001 as a school. Reopened on 2 June 2004 as a college.'
    assert not repeated_date_clauses('Which school on 1 May 2001?',src)


def test_split_scopes_by_evidence_not_order():
    from fibo_hybridqa.event_scope_v6 import split_scoped_events
    keys=[dict(event_class='Event',owner='owner',time='date',qualifier='role')]
    src=dict(context_id='c',paragraphs=[dict(id='p',text='1900 as a school, 1920 as a college')])
    g=dict(entities=[dict(id='e',class_id='Event')],object_facts=[dict(id='o',subject='e',predicate='owner',object='a')],
           data_facts=[dict(id=v,subject='e',predicate=k,value=v,evidence=[dict(source_id='p',quote=v)])
                       for k,v in [('date','1900'),('date','1920'),('role','college'),('role','school')]])
    result=split_scoped_events(g,keys,src)
    assert len(result['object_facts'])==2 and len(g['entities'])==1
    assert {tuple(sorted(x['value'] for x in result['data_facts'] if x['subject']==e['id']))
            for e in result['entities']}=={('1900','school'),('1920','college')}
    src['paragraphs'][0]['text']='1900 and 1920; school and college'
    with pytest.raises(ValueError):
        split_scoped_events(g,keys,src)
