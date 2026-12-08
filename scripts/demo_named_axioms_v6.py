"""Offline named-axiom examples; never rewrites historical experiments."""
from copy import deepcopy
from pathlib import Path
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.owl_export_v4_policy import export_schema, export_graph
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.reasoner_policy_v3 import reason
from experiment_data_hybridqa_v1 import ROOT, read, sha, load_inputs

OUT=ROOT/'outputs/named_axioms_v6_demo'


def example():
    text='A football club is a club. FootballClub and Club are synonymous here. A club home ground is the inverse of a stadium home club. Club A plays at Ground A.'
    ev=[{'source_id':'example:text','quote':text}]
    def element(id,**fields):
        return dict(id=id,label=id,description='Demonstration definition of '+id,evidence=ev,
                    origin='modeling_inference',**fields)
    schema=policy.check_schema({
        'classes':[element('Club'),element('FootballClub',equivalent_classes=['Club']),element('Stadium')],
        'object_properties':[
            element('clubHomeGround',domain='FootballClub',range='Stadium',semantic_role='club_home_ground',
                    inverse_properties=['stadiumHomeClub'],superproperties=['clubUsesStadium']),
            element('stadiumHomeClub',domain='Stadium',range='FootballClub',semantic_role='stadium_home_club'),
            element('clubUsesStadium',domain='Club',range='Stadium',semantic_role='club_uses_stadium')],
        'data_properties':[
            element('officialName',domain='FootballClub',datatype='string',semantic_role='official_name',superproperties=['name']),
            element('name',domain='Club',datatype='string',semantic_role='name')],
        'constraints':[]},{'example:text':text})
    graph={'entities':[dict(id='clubA',class_id='FootballClub',label='Club A',evidence=ev),
                       dict(id='groundA',class_id='Stadium',label='Ground A',evidence=ev)],
           'object_facts':[dict(id='homeFact',subject='groundA',predicate='stadiumHomeClub',object='clubA',evidence=ev)],
           'data_facts':[dict(id='nameFact',subject='clubA',predicate='officialName',value='Club A',unit=None,evidence=ev)],'issues':[]}
    s.save(OUT/'schema.json',schema);s.save(OUT/'graph_before.json',graph)
    s.save(OUT/'graph_after.json',enrich(schema,graph))
    export_schema(schema,OUT/'schema.owl');export_graph(schema,graph,OUT/'graph.ttl')
    report=reason(OUT/'schema.owl');s.save(OUT/'logical_validation.json',report)
    if report['status']!='passed':raise RuntimeError(report)


def historical_q008():
    base=ROOT/'outputs/hybridqa_football_35_15_v6'
    paths=[base/'frozen/schema.json',base/'frozen/functions.json',
           base/'train_replay/questions/008/graph.json',base/'train_replay/questions/008/result.json']
    guards={str(p):sha(p) for p in paths}
    schema=read(paths[0]);functions=read(paths[1]);graph=read(paths[2])
    fn=next(f for f in functions if f['id']=='club_founding_year_by_stadium_layout')
    args={'layout_orientation':'east to west'}
    try:
        before={'status':'passed','result':run_function(fn,args,schema,graph)}
    except ValueError as exc:before={'status':'failed','error':str(exc),'trace':getattr(exc,'partial_trace',[])}
    updated=deepcopy(schema)
    prop=next(p for p in updated['object_properties'] if p['id']=='club_home_ground')
    prop['inverse_properties']=['stadium_home_of']
    sources,_,_,_=load_inputs();material={}
    for source in sources.values():material.update(s.source_material(source))
    updated=policy.check_schema(updated,material)
    after=run_function(fn,args,updated,graph)
    folder=OUT/'historical_q008';folder.mkdir(parents=True,exist_ok=True)
    s.save(folder/'schema_with_manual_inverse.json',updated)
    s.save(folder/'graph_with_entailments.json',enrich(updated,graph))
    export_schema(updated,folder/'schema.owl')
    export_graph(updated,graph,folder/'graph.ttl')
    logical=reason(folder/'schema.owl');s.save(folder/'logical_validation.json',logical)
    assert before['status']=='failed' and float(after['value'])==1954 and logical['status']=='passed'
    assert all(sha(Path(p))==digest for p,digest in guards.items())
    report={'model_calls':0,'manual_demonstration_not_learned_or_rescored':True,
        'change':'Only add club_home_ground inverse_properties=[stadium_home_of] to a schema copy',
        'function_id':fn['id'],'parameters':args,'before':before,'after':after,
        'source_hashes':guards,'source_files_unchanged':True}
    s.save(folder/'comparison.json',report)
    print('Q008 manual inverse only:',before['status'],'->',after['value'],'HermiT',logical['status'])


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    example();historical_q008()
    print('Offline examples saved:',OUT)
