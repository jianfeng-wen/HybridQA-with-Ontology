"""Schema-declared identities and bindings; never infer a year from an entity ID."""
import json
from decimal import Decimal
from collections import deque


def path_values(graph, subject, path):
    current={subject}
    for index,predicate in enumerate(path):
        following={f['object'] for f in graph['object_facts'] if f['subject'] in current and f['predicate']==predicate}
        literals={f['value'] for f in graph['data_facts'] if f['subject'] in current and f['predicate']==predicate}
        if index==len(path)-1:return following|literals
        current=following
    return set()


def identity_rule(schema, class_id):
    classes={c['id']:c for c in schema['classes']}
    queue=deque([class_id]);seen=set()
    while queue:
        cid=queue.popleft()
        if cid in seen:continue
        seen.add(cid);c=classes[cid]
        if c.get('primary_key'):return cid,c['primary_key']
        queue.extend(c['parents'])
        queue.extend(c.get('equivalent_classes',[]))
        queue.extend(x['id'] for x in classes.values() if cid in x.get('equivalent_classes',[]))
    return None,[]


def assign_primary_keys(schema,graph,adapted):
    props={p['id']:p for p in schema['data_properties']}
    for e in adapted['entities']:
        owner,paths=identity_rule(schema,e['type'])
        e['primary_key']={}
        e['_primary_key_owner']=owner
        for path in paths:
            found=path_values(graph,e['id'],path)
            if len(found)==1:
                value=next(iter(found));dtype=props.get(path[-1],{}).get('datatype')
                if dtype=='integer':value=int(Decimal(value))
                elif dtype=='decimal':value=float(Decimal(value))
                elif dtype=='boolean':value=value.lower() in ('true','1')
                e['primary_key']['/'.join(path)]=value


def binding_issues(schema,graph):
    issues=[];seen={}
    for e in graph['entities']:
        owner,paths=identity_rule(schema,e['class_id']);key=[]
        for path in paths:
            values=path_values(graph,e['id'],path)
            if len(values)!=1:
                issues.append({'code':'IDENTITY_BINDING','entity_id':e['id'],'path':path,'found':len(values)})
            else:key.append(next(iter(values)))
        if paths and len(key)==len(paths):
            signature=json.dumps([owner,key],sort_keys=True)
            if signature in seen:issues.append({'code':'DUPLICATE_PRIMARY_KEY','entities':[seen[signature],e['id']],'key':key})
            seen[signature]=e['id']
    props={p['id']:p for p in schema['data_properties']}
    for fact in graph['data_facts']:
        p=props[fact['predicate']]
        if not p.get('period_path'):continue
        found=path_values(graph,fact['subject'],p['period_path'])
        if len(found)!=1:issues.append({'code':'PERIOD_BINDING','fact_id':fact['id'],'entity_id':fact['subject'],
                                     'path':p['period_path'],'found':len(found)})
    return issues
