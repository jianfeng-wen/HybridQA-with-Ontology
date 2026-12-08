"""Validate requirement references without prescribing one ontology realization."""
from collections import Counter
from typing import Literal
from . import sequential_schema_v4 as s
from .requirements_v2 import Coverage as BaseCoverage


class Coverage(BaseCoverage):
    realization:Literal['schema_elements','shared_identity','literal_value','predicate_path']='schema_elements'


def coverage_report(requirements,schema,coverage):
    kinds={v['id']:k for k,values in schema.items() for v in values}
    elements={v['id']:v for values in schema.values() for v in values}
    indexed={c['requirement_id']:c for c in coverage}
    if len(indexed)!=len(coverage) or set(indexed)!={n['id'] for n in requirements['needs']}:
        raise ValueError('Declare coverage exactly once per requirement')
    allowed={'entity':{'classes'},'relation':{'object_properties'},'attribute':{'data_properties'},
             'constraint':set(schema)}
    checks=[]
    for need in requirements['needs']:
        c=Coverage.model_validate(indexed[need['id']]).model_dump();status=c['status'];note=''
        missing=[i for i in c['schema_ids'] if i not in kinds]
        compatible=any(kinds.get(i) in allowed[need['kind']] for i in c['schema_ids'])
        if status=='unsupported':
            if c['schema_ids'] or not c['reason'].strip():raise ValueError('Unsupported requires empty IDs and a reason')
        elif not c['schema_ids'] or missing:
            status='invalid_binding';note='Unknown or empty Schema references'
        elif not compatible:
            props=[elements[i] for i in c['schema_ids'] if kinds[i]=='data_properties']
            if c['realization']=='shared_identity' and props:
                owners={p['domain'] for p in props}
                keyed=[cl for cl in schema['classes'] if cl['id'] in owners and cl['primary_key']
                       and any(all(pid in c['schema_ids'] for pid in path) for path in cl['primary_key'])]
                if keyed:note='Identity represented by shared entity and declared key/name properties'
                else:status='review_required';note='Identity declaration needs semantic/key review'
            elif c['realization']=='literal_value' and props:
                note='Requested relation/value is realized as a literal attribute; semantics remain for Judge'
            else:
                status='review_required';note='Alternative realization: requirement kind is not a mandatory Schema element type'
        checks.append({**c,'status':status,'required':need['required'],'missing_schema_ids':missing,
                       'actual_kinds':{i:kinds.get(i) for i in c['schema_ids']},'representation_note':note})
    return {'checks':checks,'counts':dict(Counter(c['status'] for c in checks)),
        'all_required_covered':all(not c['required'] or c['status']=='covered' for c in checks),
        'semantics_verified':False}


def require_valid_references(report):
    bad=[c for c in report['checks'] if c['status']=='invalid_binding']
    if bad:raise ValueError('Invalid requirement references: '+str(bad)[:2000])
    return report
