import argparse

from pathlib import Path

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import run_hybridqa_function_v6 as d
from experiment_data_hybridqa_v1 import load_inputs,read,role_environment,score
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from run_prompt_cleanup_pilot_v1 import observe_requests
from fibo_hybridqa.event_scope_v6 import ScopedPatch,validate_scopes,repeated_date_clauses,split_scoped_events
s=d.s
def patch_prompt(ps):
 """Question-guided additive patch instruction; kept as one string for reuse."""
 prompt="""Return only an additive Patch matching output_schema. Use the question solely to identify the required anchor, qualifiers, intermediate joins and output field. Inspect the corpus for evidence of each. Add only missing reusable vocabulary for this path, including distinctions needed to bind qualifiers to their correct subjects. Do not answer the question. Never put question-specific instructions, constants or answers in names, descriptions or rationale. Use only original quotes for evidence. Set constraints_upsert and remove_ids to empty arrays. If all roles are represented return an empty patch. Compare header roles and substantive assertions in every paragraph against previous_schema. Cover relevant missing reusable relationships, descriptive attributes and qualifiers, including infrequent details. Preserve distinct roles of the same type in one row or event. Represent scoped facts without collapsing multiple values. Use compatible existing terms. Never remove or upsert an existing ID. No constraints or equivalences changing frozen semantics. Cite exact short quotes with source_id from headers or original paragraphs only. No instance facts in definitions.
 """+ps['draft'].split('## Evidence boundary')[1].split('## Minimal cumulative')[0]+ps['draft'].split('## Minimal cumulative model')[1].split('2. Give')[1].split('## Relations')[0]
 prompt+="""
 required_event_evidence contains mandatory source clauses for repeated_events. Model the event in those clauses AND all other missing joins. Before drafting, check if the question distinguishes dated events by role, status or purpose. When the text describes multiple dates for one owner in different capacities, model a reusable qualified event. An owner-only primary key cannot represent it. If the existing class key is insufficient add an independent event class, owner object link, date string and role string. Use primary_key [[owner],[time],[qualifier]] with actual predicate IDs. Declare each such class in repeated_events as {event_class,owner,time,qualifier}; [] if none. Never use a particular date or role value as a field name. Preserve the other required joins."""
 return prompt


def build_prompt(ps):
 return ps['build']+"""
 For each event class with a composite key, inspect the linked passages clause by clause. For each distinct dated capacity, create a separate record with owner link, exact date and verbatim role from the same clause. Include every supported occurrence even if the owner is already linked elsewhere. Never merge by owner alone. Check each key component and its evidence before returning."""


def main():
 parser=argparse.ArgumentParser(description='Question-guided local event schema evaluation')
 parser.add_argument('holdout',type=Path)
 parser.add_argument('output',type=Path)
 parser.add_argument('indices',type=int,nargs='+')
 args=parser.parse_args()
 h=args.holdout
 out=args.output
 if len(set(args.indices))!=len(args.indices):parser.error('Duplicate test index')
 out.mkdir(exist_ok=False)
 base=read(h/'schema_frozen.json')
 F=read(h/'functions_frozen.json')
 M=read(h/'manifest.json')
 if M['split']!='test' or not set(args.indices)<=set(M['indices']):parser.error('Invalid test selection')
 assert s.digest(base)==M['schema_sha256'] and s.digest(F)==M['functions_sha256']
 S,Q,G,metric=load_inputs('test')
 train,_,_,_=load_inputs('train')
 mat={}
 for src in train.values():mat.update(s.source_material(src))
 ps=d.prompts()
 prompt=patch_prompt(ps)
 build=build_prompt(ps)
 s.save(out/'plan.json' ,dict(indices=args.indices,prompt=prompt,schema=s.digest(base),functions=s.digest(F),mode='hybrid',neighborhood=True,turns=8))
 observe_requests(out)
 def one(n):
  q=Q[n-1];src=S[q['context_id']];sample=d.sampled_source(src)
  folder=out/f'{n:03}';cache=folder/'cache'
  client=d.ModelClient(role_environment('main'))
  material={**mat,**s.source_material(src)}
  ids={e['id'] for group in base.values() for e in group}
  clauses=repeated_date_clauses(q['question'],src)
  s.save(folder/'scope_triggers.json',clauses)
  def check(p):
   p=deepcopy(p)
   events=p.pop('repeated_events')
   if clauses and not events:raise ValueError('Multiple dated roles found. Declare the independent event and repeated_events composite key.')
   p['constraints_upsert']=[]
   if p['remove_ids']:raise ValueError('No removals')
   for k in base:
    for e in p[k+'_upsert']:
     if e['id'] in ids:raise ValueError('Omit existing ID '+e['id'])
     s.check_evidence(e['evidence'],s.source_material(src))
   validate_scopes(d.policy.patch_schema(base,p,material,sample),events)
   return dict(p,repeated_events=events)
  try:
   print(n,'patch',flush=True)
   p,_=s.invoke(client,prompt,dict(previous_schema=base,sampled_source=sample,question=q['question'],required_event_evidence=clauses),ScopedPatch,check,cache)
   s.save(folder/'event_keys.json',p.pop('repeated_events'))
   print(n,[x['id'] for k in base for x in p[k+'_upsert']],flush=True)
 
   schema=d.policy.patch_schema(base,p,material,sample)
   s.save(folder/'patch.json',p);s.save(folder/'schema.json',schema)
   if not d.schema_logic(schema,folder/'logic'):raise ValueError('OWL failed')
   print(n,'build',flush=True)
   graph,_,units=d.build_graph(client,build,src,schema,cache)
   graph=split_scoped_events(graph,read(folder/'event_keys.json'),src)
   s.save(folder/'graph.json',graph);s.save(folder/'units.json',units)
   for arm,sch,g in [('overlay',schema,graph)]:
    print(n,arm,flush=True)
    trace=run_agent(client,ps['agent'],q['question'],deepcopy(sch),deepcopy(g),cache/arm,max_turns=8,functions=deepcopy(F),mode='hybrid',neighborhood=True)
    s.save(folder/arm/'trace.json',trace)
    s.save(folder/arm/'score.json',score(trace,G[q['id']],metric))
   print(n,'done',flush=True)
  except Exception as exc:
   print(n,'failed',type(exc).__name__,flush=True)
   if isinstance(exc,ValueError):s.save(folder/'error.json',str(exc)[:1800])
  finally:client.close()
 with ThreadPoolExecutor(3) as pool:list(pool.map(one,args.indices))
 if any(not (out/f'{n:03}/overlay/score.json').exists() for n in args.indices):raise SystemExit('Incomplete experiment')
 

if __name__=='__main__':main()
