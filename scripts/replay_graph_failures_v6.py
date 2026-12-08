"""Replay the three recorded v5 failures locally; no new LLM calls or gold use."""
import json
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa.source_units_hybridqa_v6 import validate_context,expand_graph
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.coverage_policy_v6 import coverage_report
from fibo_hybridqa.requirements_v6 import validate_draft
from fibo_hybridqa.hybridqa_data import sampled_source
from fibo_hybridqa.owl_export_v4_policy import export_schema
from fibo_hybridqa.reasoner_policy_v3 import reason
from experiment_data_hybridqa_v1 import ROOT,load_inputs,read


def raw_response(path):
    raw=read(path)['attempts'][-1]['raw_response'].strip()
    if raw.startswith('```'):raw=raw.split('\n',1)[1].rsplit('```',1)[0]
    return json.loads(raw)


def main():
    old=ROOT/'outputs/hybridqa_football_oak_catalog_v5/pilot5/train'
    out=ROOT/'outputs/hybridqa_football_robust_v6/failure_replay';out.mkdir(parents=True,exist_ok=True)
    sources,qs,_,_=load_inputs();material={};checks=[]
    for q in qs[:3]:material.update(s.source_material(sources[q['context_id']]))
    records=[read(p).get('response',{}) for p in (old/'cache').glob('*.json') if not p.name.startswith('failed-')]
    units=next(r for r in records if {u['id'] for u in r.get('units',[])}=={'rank','apps'})
    source=sources[qs[0]['context_id']];schema=read(old/'questions/001/schema_draft.json')
    context=validate_context(units,source)
    graph=expand_graph(raw_response(old/'cache/failed-06154ef59afbdc6e619e65a149af693d3c3798271a5aa49159104889b4372bb0.json'),source,schema,context)
    check_graph({k:graph[k] for k in ('entities','object_facts','data_facts','issues')},schema,s.source_material(source))
    area=[f for f in graph['data_facts'] if f['predicate']=='nationArea' and f['value']=='505990']
    assert area and area[0]['unit']['kind']=='physical' and area[0]['unit']['unit']=='km2'
    s.save(out/'q001_graph.json',graph);s.save(out/'q001_units.json',context)
    checks.append({'sequence':1,'original_error':'unit_ref not in catalog','repaired_spain_area':area[0],
                   'entities':len(graph['entities']),'quarantined':len(graph['quarantined'])})
    source=sources[qs[2]['context_id']];previous=read(old/'questions/002/schema_adopted.json')
    requirements=read(old/'questions/003/requirements.json')['requirements']
    patch=raw_response(old/'cache/failed-158acde6605779dea7e79ed5569644855f6a85340848e2c7c542b9156ac76624.json')
    patch=validate_draft(patch,previous,requirements,material,sampled_source(source))
    schema=policy.patch_schema(previous,patch['schema_patch'],material)
    report=coverage_report(requirements,schema,patch['coverage'])
    s.save(out/'q003_schema.json',schema);s.save(out/'q003_coverage.json',report)
    export_schema(schema,out/'q003_schema.owl');logical=reason(out/'q003_schema.owl');s.save(out/'q003_logical_validation.json',logical)
    checks.append({'sequence':3,'original_error':'relation need mapped to identity/name attributes',
                   'coverage_counts':report['counts'],'hermit':logical['status'],'semantics_verified':False})
    source=sources[qs[4]['context_id']];schema=read(old/'questions/005/schema_candidate.json')
    units=read(old/'questions/005/initial/source_units.json')
    context=validate_context({k:units[k] for k in ('units','bindings','issues')},source)
    graph=expand_graph(raw_response(old/'cache/failed-94515c01da877397f0e1f5f3b5c1fe8c0ab5657edecfa42b04482b37b7030469.json'),source,schema,context)
    ids=[x['id'] for k in ('entities','object_facts','data_facts') for x in graph[k]];assert len(ids)==len(set(ids))
    check_graph({k:graph[k] for k in ('entities','object_facts','data_facts','issues')},schema,s.source_material(source))
    s.save(out/'q005_graph.json',graph)
    checks.append({'sequence':5,'original_error':'duplicate fact IDs','unique_ids':True,
                   'entities':len(graph['entities']),'facts':len(graph['object_facts'])+len(graph['data_facts']),
                   'quarantined':len(graph['quarantined'])})
    s.save(out/'summary.json',{'scope':'Recorded raw-output replay only; no QA-score/generalization claim','checks':checks})
    print('Raw failure replay passed for questions 1, 3, 5')


if __name__=='__main__':main()
