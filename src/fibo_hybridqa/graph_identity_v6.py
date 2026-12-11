"""Generate graph IDs in code; never guess ambiguous model entity references."""
from copy import deepcopy
from collections import defaultdict
from . import sequential_schema_v4 as s


def normalize_graph_ids(value,schema,context_id):
    graph=deepcopy(value);old_entities=graph['entities'];lookup=defaultdict(list);audit=[];rejected=[]
    classes={c['id']:c for c in schema['classes']}
    props={p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
    canonical={}
    for e in old_entities:
        old=e['id'];cls=classes.get(e['class_id'],{});key=[]
        for path in cls.get('primary_key',[]):
            if len(path)!=1: key=[];break
            values=sorted({f['value'] for f in graph['data_facts'] if f['subject']==old and f['predicate']==path[0]})
            if len(values)!=1:key=[];break
            key.append([path,values[0]])
        fallback=[e['label'].casefold(),sorted((x['source_id'],x['quote']) for x in e['evidence'])]
        eid='E_'+s.digest([context_id,e['class_id'],key or fallback])[:24]
        item={**e,'id':eid}
        if eid not in canonical:canonical[eid]=item
        else:
            evidence={s.digest(x):x for x in canonical[eid]['evidence']+item['evidence']}
            canonical[eid]['evidence']=list(evidence.values())
        if eid not in lookup[old]:lookup[old].append(eid)
        audit.append({'kind':'entity','model_id':old,'generated_id':eid})
    graph['entities']=list(canonical.values())
    def resolve(old,target):
        candidates=lookup.get(old,[])
        if target:candidates=[i for i in candidates if s.subclass(canonical[i]['class_id'],target,schema)]
        if len(candidates)!=1:raise ValueError('Unknown/ambiguous entity reference '+str(old)+' for '+str(target))
        return candidates[0]
    for group,prefix in [('object_facts','O_'),('data_facts','D_')]:
        unique={}
        for fact in graph[group]:
            f=deepcopy(fact);p=props.get(f['predicate'],{})
            try:
                f['subject']=resolve(f['subject'],p.get('domain'))
                if group=='object_facts':f['object']=resolve(f['object'],p.get('range'))
            except ValueError as exc:
                rejected.append({'kind':group,'item':fact,'reason':str(exc)});continue
            identity=[context_id,f['subject'],f['predicate'],f.get('object',f.get('value')),
                      f.get('unit_ref'),f.get('unit')]
            fid=prefix+s.digest(identity)[:24];f['id']=fid
            if fid not in unique:unique[fid]=f
            else:
                evidence={s.digest(e):e for e in unique[fid]['evidence']+f['evidence']}
                unique[fid]['evidence']=list(evidence.values())
            audit.append({'kind':group,'model_id':fact['id'],'generated_id':fid})
        graph[group]=list(unique.values())
    return graph,{'id_map':audit,'quarantined_references':rejected,'strategy':'context/type/key-or-evidence hash; fact content hash'}


def canonicalize_fact_ids(graph,context_id):
    """Use resolved units, not model unit aliases, in final fact identities."""
    id_map={}
    for group,prefix in [('object_facts','O_'),('data_facts','D_')]:
        unique={}
        for fact in graph[group]:
            unit=fact.get('unit') or {}
            signature=[context_id,fact['subject'],fact['predicate'],fact.get('object',fact.get('value')),
                       [unit.get(k) for k in ('kind','unit','multiplier')]]
            fid=prefix+s.digest(signature)[:24];id_map[fact['id']]=fid
            if fid not in unique:unique[fid]={**fact,'id':fid}
            else:
                evidence={s.digest(e):e for e in unique[fid]['evidence']+fact['evidence']}
                unique[fid]['evidence']=list(evidence.values())
                chunks=list(dict.fromkeys(
                    unique[fid].get('chunk_ids',[])+fact.get('chunk_ids',[])
                ))
                if chunks:unique[fid]['chunk_ids']=chunks
        graph[group]=list(unique.values())
    return id_map
