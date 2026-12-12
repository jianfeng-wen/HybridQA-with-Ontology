"""Generate graph IDs in code; resolve only deterministic, class-scoped references."""
from collections import Counter, defaultdict
from copy import deepcopy
import unicodedata
from . import sequential_schema_v4 as s


class _TypedClassMismatch(ValueError):
    def __init__(self,requested,candidate,actual_class,target_class):
        super().__init__('Entity class mismatch for '+str(requested)+': '+actual_class+
                         ' is not a '+target_class)
        self.requested=requested
        self.candidate=candidate
        self.actual_class=actual_class
        self.target_class=target_class


def normalized_reference(value):
    text=unicodedata.normalize('NFKC',str(value)).casefold()
    return ''.join(char for char in text if char.isalnum())


def exact_reference(value):
    return ' '.join(unicodedata.normalize('NFKC',str(value)).split()).casefold()


def normalize_graph_ids(value,schema,context_id):
    graph=deepcopy(value);old_entities=graph['entities'];lookup=defaultdict(set);audit=[];rejected=[]
    bindings=[];repairs=[]
    classes={c['id']:c for c in schema['classes']}
    props={p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
    object_props=[p for p in schema['object_properties']]
    canonical={};aliases=defaultdict(set)
    def add_alias(kind,raw,eid):
        key=exact_reference(raw) if kind!='normalized' else normalized_reference(raw)
        if key:aliases[(kind,key)].add(eid)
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
        lookup[old].add(eid)
        lookup[eid].add(eid)
        alias_values=[e['label'],*[value for _,value in key]]
        for alias in alias_values:
            add_alias('label',alias,eid)
            add_alias('normalized',alias,eid)
        add_alias('model_id',old,eid)
        audit.append({'kind':'entity','model_id':old,'generated_id':eid,
                      'class_id':e['class_id'],'aliases':alias_values})
    graph['entities']=list(canonical.values())
    def candidate_sets(old):
        return [
            ('model_id',set(lookup.get(old,set()))),
            ('label',set(aliases.get(('label',exact_reference(old)),set()))),
            ('normalized',set(aliases.get(('normalized',normalized_reference(old)),set()))),
        ]
    def resolve(old,target=None):
        ambiguous=[];existing=set()
        for strategy,candidates in candidate_sets(old):
            existing.update(candidates)
            if target:
                candidates={i for i in candidates if s.subclass(canonical[i]['class_id'],target,schema)}
            if len(candidates)==1:return next(iter(candidates)),strategy
            if len(candidates)>1:
                ambiguous.extend(sorted(candidates))
        suffix=' for '+str(target) if target else ''
        if ambiguous:
            raise ValueError('Ambiguous entity reference '+str(old)+suffix+': '+repr(sorted(set(ambiguous))))
        if target and len(existing)==1:
            candidate=next(iter(existing))
            raise _TypedClassMismatch(old,candidate,canonical[candidate]['class_id'],target)
        raise ValueError('Unknown entity reference '+str(old)+suffix)
    def reify_shorthand(fact):
        p=props.get(fact['predicate'])
        if not p or p.get('domain') not in classes or not p.get('range'):
            return None
        association=p['domain'];association_class=classes[association]
        participants=[q for q in object_props if q.get('domain')==association]
        participant_ids={q['id'] for q in participants}
        primary_key=association_class.get('primary_key',[])
        if (len(participants)!=2
                or any(len(path)!=1 or path[0] not in participant_ids for path in primary_key)):
            return None
        other=next((q for q in participants if q['id']!=p['id']),None)
        if other is None:return None
        try:
            subject,subject_strategy=resolve(fact['subject'])
            target,target_strategy=resolve(fact['object'])
        except ValueError:
            return None
        if not s.subclass(canonical[subject]['class_id'],p['range'],schema):
            return None
        if not s.subclass(canonical[target]['class_id'],other['range'],schema):
            return None
        eid='E_'+s.digest(['reified',context_id,association,subject,target,p['id'],other['id']])[:24]
        if eid not in canonical:
            canonical[eid]={'id':eid,'class_id':association,
                'label':association_class.get('label',association)+' '+str(subject)+' '+str(target),
                'evidence':deepcopy(fact['evidence'])}
            lookup[eid].add(eid)
            audit.append({'kind':'entity','model_id':fact['id']+'_reified',
                          'generated_id':eid,'class_id':association,
                          'strategy':'shorthand_reification'})
        repairs.append({'code':'shorthand_reification_repaired','severity':'warning',
            'original_fact_id':fact['id'],'association_class':association,
            'association_id':eid,'properties':[p['id'],other['id']],
            'subject':subject,'object':target,
            'subject_strategy':subject_strategy,'object_strategy':target_strategy})
        return [
            {**deepcopy(fact),'id':fact['id'],'subject':eid,'predicate':p['id'],
             'object':subject},
            {**deepcopy(fact),'id':fact['id']+'Season','subject':eid,
             'predicate':other['id'],'object':target},
        ]
    def reject(code,group,item,message,severity='critical',details=None):
        row={'code':code,'severity':severity,'kind':group,'item_id':item.get('id'),
             'message':message}
        if details:row.update(details)
        rejected.append({'kind':group,'item':item,'reason':message,'code':code,'severity':severity})
        return row
    omissions=[]
    def omit(error,group,item):
        row={'code':'domain_range_mismatch','severity':'warning','kind':group,
             'item_id':item.get('id'),'predicate':item.get('predicate'),
             'requested':error.requested,'resolved_entity_id':error.candidate,
             'actual_class':error.actual_class,'expected_class':error.target_class,
             'message':str(error),
             'interpretation':'Schema cannot represent this source fact coherently; the fact was omitted without entering the graph.'}
        binding_issues.append(row)
        omissions.append({'kind':group,'item':item,'reason':str(error),
            'code':'domain_range_mismatch','severity':'warning',
            'resolved_entity_id':error.candidate,'actual_class':error.actual_class,
            'expected_class':error.target_class})
        return row
    binding_issues=[]
    for group,prefix in [('object_facts','O_'),('data_facts','D_')]:
        unique={}
        queue=[(fact,False) for fact in graph[group]]
        index=0
        while index<len(queue):
            fact,derived=queue[index];index+=1
            f=deepcopy(fact);p=props.get(f['predicate'],{})
            if not p:
                binding_issues.append(reject('unknown_predicate',group,fact,
                    'Unknown predicate '+str(f.get('predicate')),'critical'))
                continue
            try:
                f['subject'],subject_strategy=resolve(f['subject'],p.get('domain'))
                bindings.append({'kind':group,'fact_id':fact['id'],'role':'subject',
                    'requested':fact['subject'],'resolved':f['subject'],
                    'target_class':p.get('domain'),'strategy':subject_strategy})
                if group=='object_facts':
                    f['object'],object_strategy=resolve(f['object'],p.get('range'))
                    bindings.append({'kind':group,'fact_id':fact['id'],'role':'object',
                        'requested':fact['object'],'resolved':f['object'],
                        'target_class':p.get('range'),'strategy':object_strategy})
            except _TypedClassMismatch as exc:
                repaired=reify_shorthand(fact) if group=='object_facts' and not derived else None
                if repaired:
                    queue.extend((item,True) for item in repaired)
                    continue
                omit(exc,group,fact)
                continue
            except ValueError as exc:
                repaired=reify_shorthand(fact) if group=='object_facts' and not derived else None
                if repaired:
                    queue.extend((item,True) for item in repaired)
                    continue
                code='ambiguous_reference' if 'Ambiguous' in str(exc) else 'unresolved_or_type_mismatch'
                binding_issues.append(reject(code,group,fact,str(exc),'critical',
                    {'predicate':fact.get('predicate'),
                     'requested':fact.get('object') if group=='object_facts' else fact.get('subject')}))
                continue
            identity=[context_id,f['subject'],f['predicate'],f.get('object',f.get('value')),
                      f.get('unit_ref'),f.get('unit')]
            fid=prefix+s.digest(identity)[:24];f['id']=fid
            if fid not in unique:unique[fid]=f
            else:
                evidence={s.digest(e):e for e in unique[fid]['evidence']+f['evidence']}
                unique[fid]['evidence']=list(evidence.values())
            audit.append({'kind':group,'model_id':fact['id'],'generated_id':fid,
                          'derived':derived})
        graph[group]=list(unique.values())
    graph['entities']=list(canonical.values())
    strategy_counts=Counter(row['strategy'] for row in bindings)
    report={'version':'typed-reference-binding-v1',
        'strategy_order':['model_id','label','normalized_name'],
        'reference_count':len(bindings)+len(rejected)+len(omissions),
        'resolved_reference_count':sum(row['resolved'] is not None for row in bindings),
        'resolved_by_strategy':dict(sorted(strategy_counts.items())),
        'quarantined_reference_count':len(rejected),
        'schema_boundary_omission_count':len(omissions),
        'repaired_reification_count':len(repairs),
        'issues':binding_issues,
        'repairs':repairs,
        'critical_count':sum(row.get('severity')=='critical' for row in binding_issues),
        'passed':not any(row.get('severity')=='critical' for row in binding_issues)}
    return graph,{'id_map':audit,'bindings':bindings,'binding_report':report,
        'quarantined_references':rejected,
        'schema_boundary_omissions':omissions,
        'strategy':'typed class-scoped model-id/label/normalized-name; deterministic shorthand reification; fact content hash'}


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
        graph[group]=list(unique.values())
    return id_map
