"""Project per-question graphs into one identity-scoped domain graph."""
from copy import deepcopy
from collections import defaultdict
import hashlib
import json
import unicodedata

from . import sequential_schema_v4 as s


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()


def normalized(value):
    text=unicodedata.normalize('NFKC',str(value)).casefold()
    return ''.join(char for char in text if char.isalnum())


def association_classes(schema):
    classes={c['id']:c for c in schema['classes']}
    result=set()
    for class_id,item in classes.items():
        participants=[p for p in schema['object_properties'] if p.get('domain')==class_id]
        object_ids={p['id'] for p in participants}
        key=item.get('primary_key',[])
        if len(participants)==2 and key and any(path and path[-1] in object_ids for path in key):
            result.add(class_id)
    return result


def entity_identity(entity,context_id,graph,schema,associations):
    class_id=entity['class_id']
    if class_id in associations:return ['context',context_id,entity['id']]
    item=next((row for row in schema['classes'] if row['id']==class_id),None)
    if item is None:return None
    key=[]
    for path in item.get('primary_key',[]):
        if len(path)!=1:key=[];break
        values=sorted({fact['value'] for fact in graph['data_facts']
            if fact['subject']==entity['id'] and fact['predicate']==path[0]})
        if len(values)!=1:key=[];break
        key.append(['primary_key',path[0],values[0]])
    if not key:key=['label',normalized(entity['label'])]
    return ['domain',class_id,*key]


def build_shared_graph(schema,context_graphs):
    associations=association_classes(schema)
    classes={c['id']:c for c in schema['classes']}
    object_props={p['id']:p for p in schema['object_properties']}
    data_props={p['id']:p for p in schema['data_properties']}
    entities={};identity_map={};skipped=[]
    for context_id,graph in context_graphs.items():
        for entity in graph['entities']:
            identity=entity_identity(entity,context_id,graph,schema,associations)
            if identity is None:
                skipped.append({'kind':'entity','context_id':context_id,
                    'item_id':entity['id'],'reason':'class_not_in_final_schema'})
                continue
            shared_id='E_'+digest(identity)[:24]
            identity_map[(context_id,entity['id'])]=shared_id
            if shared_id not in entities:
                entities[shared_id]={**deepcopy(entity),'id':shared_id,
                    '_source_contexts':[context_id]}
            else:
                target=entities[shared_id]
                evidence={digest(row):row for row in target.get('evidence',[])}
                evidence.update({digest(row):row for row in entity.get('evidence',[])})
                target['evidence']=list(evidence.values())
                if context_id not in target['_source_contexts']:
                    target['_source_contexts'].append(context_id)
    fact_groups={}
    for context_id,graph in context_graphs.items():
        for kind,prefix,value_key in (
                ('object_facts','O_','object'),('data_facts','D_','value')):
            for fact in graph[kind]:
                subject=identity_map.get((context_id,fact['subject']))
                if subject is None:
                    skipped.append({'kind':kind,'context_id':context_id,
                        'item_id':fact['id'],'reason':'unmapped_subject'})
                    continue
                if kind=='data_facts':
                    prop=data_props.get(fact['predicate'])
                    if prop is None or not s.subclass(
                            entities[subject]['class_id'],prop['domain'],schema):
                        skipped.append({'kind':kind,'context_id':context_id,
                            'item_id':fact['id'],'reason':'data_property_or_domain_missing'})
                        continue
                    target=fact['value'];unit=fact.get('unit')
                else:
                    prop=object_props.get(fact['predicate'])
                    target=identity_map.get((context_id,fact['object']))
                    if (prop is None or target is None or
                            not s.subclass(entities[subject]['class_id'],prop['domain'],schema) or
                            not s.subclass(entities[target]['class_id'],prop['range'],schema)):
                        skipped.append({'kind':kind,'context_id':context_id,
                            'item_id':fact['id'],'reason':'object_property_or_endpoints_missing'})
                        continue
                    unit=None
                identity=[kind,subject,fact['predicate'],target,
                    [unit.get(key) for key in ('kind','unit','multiplier')] if unit else None]
                shared_id=prefix+digest(identity)[:24]
                if shared_id not in fact_groups:
                    fact_groups[shared_id]={**deepcopy(fact),'id':shared_id,
                        'subject':subject,**({value_key:target} if value_key else {}),
                        '_source_contexts':[context_id]}
                else:
                    row=fact_groups[shared_id]
                    evidence={digest(item):item for item in row.get('evidence',[])}
                    evidence.update({digest(item):item for item in fact.get('evidence',[])})
                    row['evidence']=list(evidence.values())
                    if context_id not in row['_source_contexts']:
                        row['_source_contexts'].append(context_id)
    graph={'entities':list(entities.values()),'object_facts':[],
        'data_facts':[],'issues':[],'quarantined':[]}
    for row in fact_groups.values():
        graph['object_facts' if row['id'].startswith('O_') else 'data_facts'].append(row)
    merged_entities=sum(max(0,len(entity['_source_contexts'])-1) for entity in entities.values())
    report={'version':'shared-domain-graph-v1','contexts':sorted(context_graphs),
        'input_entity_count':sum(len(graph['entities']) for graph in context_graphs.values()),
        'shared_entity_count':len(entities),'merged_entity_occurrences':merged_entities,
        'object_fact_count':len(graph['object_facts']),'data_fact_count':len(graph['data_facts']),
        'skipped_count':len(skipped),'skipped':skipped[:100],
        'association_classes':sorted(associations),
        'identity_scope':'associations context-scoped; ordinary classes class+primary-key/label scoped'}
    return graph,report
