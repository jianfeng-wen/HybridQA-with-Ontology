"""Validate additive event identities without rewriting frozen definitions."""
from .schema_policy_v6 import Patch
from .sequential_schema_v4 import Strict


class EventKey(Strict):
    event_class: str
    owner: str
    time: str
    qualifier: str


class ScopedPatch(Patch):
    repeated_events: list[EventKey]


def validate_scopes(schema, events):
    classes = {x['id']: x for x in schema['classes']}
    objects = {x['id']: x for x in schema['object_properties']}
    data = {x['id']: x for x in schema['data_properties']}
    for event in events:
        cls = event['event_class']
        fields = [event[k] for k in ('owner','time','qualifier')]
        keys = classes.get(cls, {}).get('primary_key', [])
        if len(set(fields)) != 3 or any([f] not in keys for f in fields):
            raise ValueError('Repeated event needs distinct direct owner, time and qualifier key paths')
        for field, catalog in zip(fields, (objects, data, data)):
            if catalog.get(field, {}).get('domain') != cls:
                raise ValueError('Event key must link the owner and store time and qualifier on the event')


def repeated_date_clauses(question, source):
    """Detect repeated English date + capacity clauses sharing a question date."""
    import re
    date = r"\b[0-3]?\d\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{4}\b"
    requested = {x.casefold() for x in re.findall(date, question, re.I)}
    hits = []
    for paragraph in source['paragraphs']:
        for sentence in re.split(r'(?<=[.!?])\s+', paragraph['text']):
            pairs = re.findall('('+date+r')\s+as\s+([^,;.?!]+)', sentence, re.I)
            if (len({d.casefold() for d,_ in pairs})>1 and len({r.strip().casefold() for _,r in pairs})>1
                    and requested.intersection(d.casefold() for d,_ in pairs)):
                hits.append(dict(source_id=paragraph['id'],quote=sentence))
    return hits


def split_scoped_events(graph, events, source):
    """Split only one-owner events with unambiguous verbatim date-role pairs."""
    from copy import deepcopy
    import re
    from .graph_identity_v6 import canonicalize_fact_ids
    from .sequential_schema_v4 import digest
    texts = {p['id']:p['text'] for p in source['paragraphs']}
    result = deepcopy(graph)
    audit = []
    for key in events:
        for entity in list(result['entities']):
            if entity['class_id'] != key['event_class']:
                continue
            eid = entity['id']
            attrs = [f for f in result['data_facts'] if f['subject']==eid]
            dates = [f for f in attrs if f['predicate']==key['time']]
            roles = [f for f in attrs if f['predicate']==key['qualifier']]
            if max(len(dates),len(roles)) < 2:
                continue
            links = [f for f in result['object_facts'] if eid in (f['subject'],f['object'])]
            if (len(links)!=1 or links[0]['subject']!=eid or links[0]['predicate']!=key['owner']
                    or len(attrs)!=len(dates)+len(roles)):
                raise ValueError('Ambiguous extra event bindings; cannot split safely')
            pairs=[]
            for date in dates:
                for role in roles:
                    common={e['source_id'] for e in date['evidence']} & {e['source_id'] for e in role['evidence']}
                    pattern=r'(?<!\w)'+re.escape(date['value'])+r'\s+as\s+(?:(?:a|an|the)\s+)?'+re.escape(role['value'])+r'(?!\w)'
                    for sid in sorted(common):
                        match=re.search(pattern,texts.get(sid,''),re.I)
                        if match:
                            pairs.append((date,role,dict(source_id=sid,quote=match.group())))
                            break
            if (not dates or not roles or len(pairs)!=max(len(dates),len(roles))
                    or {x['id'] for pair in pairs for x in pair[:2]}!={x['id'] for x in attrs}):
                raise ValueError('No unambiguous source alignment for repeated event')
            result['entities'].remove(entity)
            result['object_facts'].remove(links[0])
            result['data_facts']=[f for f in result['data_facts'] if f['subject']!=eid]
            for date,role,ev in pairs:
                new='E_'+digest([source['context_id'],entity['class_id'],links[0]['object'],date['value'],role['value']])[:24]
                if any(e['id']==new for e in result['entities']):
                    raise ValueError('Duplicate scoped event')
                result['entities'].append(dict(entity,id=new,label=ev['quote'],evidence=[ev]))
                result['object_facts'].append(dict(links[0],subject=new))
                result['data_facts'].extend(dict(f,subject=new,evidence=[ev]) for f in (date,role))
                audit.append(dict(original=eid,generated=new,evidence=ev))
    if audit:
        canonicalize_fact_ids(result,source['context_id'])
        stats=result.get('construction_quality',{}).get('build_fidelity',{})
        stats.update(entity_count=len(result['entities']),object_fact_count=len(result['object_facts']),data_fact_count=len(result['data_facts']))
    result['event_splits']=audit
    return result
