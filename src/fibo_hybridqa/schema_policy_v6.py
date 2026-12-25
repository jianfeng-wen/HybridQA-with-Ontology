"""TBox-only schema modeling without external Data Cube dependencies."""
import re
from copy import deepcopy
from typing import Literal

from pydantic import Field

from . import sequential_schema_v4 as s


class ClassDef(s.ClassDef):
    equivalent_classes: list[str] = Field(default_factory=list)


class PropertyFields(s.Strict):
    semantic_role: str = Field(min_length=1)
    equivalent_properties: list[str] = Field(default_factory=list)
    superproperties: list[str] = Field(default_factory=list)


class ObjectDef(s.ObjectDef, PropertyFields):
    inverse_properties: list[str] = Field(default_factory=list)


class DataDef(s.DataDef, PropertyFields):
    pass


class ConstraintDef(s.Element):
    kind: Literal['disjoint_classes', 'min_cardinality', 'max_cardinality',
                  'exact_cardinality', 'some_values_from', 'all_values_from']
    class_id: str
    other_class: str | None = None
    property_id: str | None = None
    count: int | None = Field(default=None, ge=0)
    filler_class: str | None = None


class Schema(s.Strict):
    classes: list[ClassDef] = Field(default_factory=list)
    object_properties: list[ObjectDef] = Field(default_factory=list)
    data_properties: list[DataDef] = Field(default_factory=list)
    constraints: list[ConstraintDef] = Field(default_factory=list)


class Patch(s.Strict):
    classes_upsert: list[ClassDef] = Field(default_factory=list)
    object_properties_upsert: list[ObjectDef] = Field(default_factory=list)
    data_properties_upsert: list[DataDef] = Field(default_factory=list)
    constraints_upsert: list[ConstraintDef] = Field(default_factory=list)
    remove_ids: list[str] = Field(default_factory=list)
    rationale: str


def core_schema(schema):
    """Compatibility view for old type/path validation; extended axioms stay in S."""
    result = deepcopy(schema)
    # Old validators accept only parents. A named class equivalence is mutual
    # subsumption; keep this compatibility view local, never rewrite learned S.
    for c in result['classes']:
        c['parents']=sorted(set(c['parents']) | set(c.get('equivalent_classes',[])) |
            {x['id'] for x in schema['classes'] if c['id'] in x.get('equivalent_classes',[])})
        c.pop('equivalent_classes',None)
    for group in ('object_properties', 'data_properties'):
        for p in result[group]:
            for key in ('semantic_role', 'equivalent_properties', 'superproperties', 'inverse_properties'): p.pop(key, None)
    result['constraints'] = [{k:v for k,v in c.items() if k!='filler_class'}
        for c in result['constraints'] if c['kind'] in ('disjoint_classes','min_cardinality','max_cardinality')]
    return result


def normalized(value):
    return re.sub(r'[^a-z0-9]+', '', value.lower())


def signature(prop, group):
    return (group, prop['domain'], prop.get('range', prop.get('datatype')), normalized(prop['semantic_role']))


def equivalent_groups(schema):
    props = {p['id']:p for g in ('object_properties','data_properties') for p in schema[g]}
    groups = []
    for pid in props:
        if any(pid in g for g in groups): continue
        pending=[pid]; group=set()
        while pending:
            current=pending.pop()
            if current in group: continue
            group.add(current)
            pending.extend(props[current].get('equivalent_properties',[]))
            pending.extend(p['id'] for p in props.values() if current in p.get('equivalent_properties',[]))
        groups.append(group)
    return groups


def check_schema(value, material, allow_empty=False):
    schema = Schema.model_validate(value).model_dump()
    from .temporal_foundation_v6 import require_integration, schema_material
    trusted_material = schema_material(schema, material)
    ids=[x['id'] for values in schema.values() for x in values]
    if len(ids)!=len(set(ids)):raise ValueError('Schema IDs must be unique across kinds')
    classes={c['id']:c for c in schema['classes']}
    for cid,c in classes.items():
        for target in c['equivalent_classes']:
            if target==cid or target not in classes:
                raise ValueError('equivalentClass requires another known class: '+cid+' -> '+target)
    s.check_schema(core_schema(schema), trusted_material, allow_empty=allow_empty)
    props={p['id']:p for g in ('object_properties','data_properties') for p in schema[g]}
    kinds={p['id']:g for g in ('object_properties','data_properties') for p in schema[g]}
    for pid,p in props.items():
        for target in p['equivalent_properties']:
            if target==pid or target not in props or signature(p,kinds[pid])!=signature(props[target],kinds[target]):
                raise ValueError('equivalentProperty requires same domain, range/datatype and semantic_role: '+pid+' -> '+target)
        for target in p['superproperties']:
            parent=props.get(target)
            if target==pid or parent is None or kinds[pid]!=kinds[target]:
                raise ValueError('subPropertyOf requires another property of the same kind: '+pid+' -> '+target)
            domain_ok=s.subclass(p['domain'],parent['domain'],schema)
            range_ok=(s.subclass(p['range'],parent['range'],schema) if kinds[pid]=='object_properties'
                      else p['datatype']==parent['datatype'])
            if not domain_ok or not range_ok:
                raise ValueError('subPropertyOf requires compatible domain/range or identical datatype: '+pid+' -> '+target)
            if kinds[pid]=='data_properties' and any(p.get(k)!=parent.get(k) for k in ('numeric_role','period_path','comparison_keys')):
                raise ValueError('Data subPropertyOf must preserve numeric/unit and comparison semantics: '+pid+' -> '+target)
        for target in p.get('inverse_properties',[]):
            inverse=props.get(target)
            if target==pid or inverse is None or kinds[target]!='object_properties':
                raise ValueError('inverseOf requires another object property: '+pid+' -> '+target)
            if not all(s.subclass(a,b,schema) and s.subclass(b,a,schema) for a,b in
                       [(p['domain'],inverse['range']),(p['range'],inverse['domain'])]):
                raise ValueError('inverseOf requires reversed compatible domain/range: '+pid+' -> '+target)
    groups=equivalent_groups(schema)
    seen={}
    for pid,p in props.items():
        key=signature(p,kinds[pid])
        if key in seen and not any({seen[key],pid}<=g for g in groups):
            raise ValueError('Duplicate semantic property; reuse '+seen[key]+' or explicitly declare justified equivalent_properties: '+pid)
        seen[key]=pid
    for c in schema['constraints']:
        s.check_evidence(c['evidence'],material)
        if c['class_id'] not in classes: raise ValueError('Unknown constrained class')
        if c['kind']=='disjoint_classes': continue
        p=props.get(c['property_id'])
        if not p or not s.subclass(c['class_id'],p['domain'],schema):
            raise ValueError('Constraint property must have a compatible domain: '+c['id'])
        if c['kind'] in ('some_values_from','all_values_from'):
            if kinds[p['id']]!='object_properties' or c['filler_class'] not in classes:
                raise ValueError('Quantified restriction requires object property and known filler class: '
                    f"constraint={c['id']}, property={p['id']}, property_kind={kinds[p['id']]}, "
                    f"filler_class={c['filler_class']!r}. String enums belong in data-property "
                    'definitions; do not encode literal values as class restrictions.')
            if not s.subclass(c['filler_class'],p['range'],schema):
                raise ValueError('Restriction filler must be compatible with property range')
        elif c['count'] is None: raise ValueError('Cardinality restriction needs count')
    require_integration(schema)
    return schema


def tbox_sample_guard(previous, patch, sampled_source):
    """Reject exact example-value concepts and dated class IDs, not lexical semantics."""
    existing={x['id'] for values in previous.values() for x in values}
    headers={normalized(c['text']) for r in sampled_source.get('column_header_rows',[]) for c in r['cells']}
    values={normalized(c['text']) for r in sampled_source.get('sample_rows',[]) for c in r['cells']}
    values.discard('')
    for group in ('classes','object_properties','data_properties'):
        for e in patch[group+'_upsert']:
            if e['id'] in existing: continue
            if any(normalized(e[key]) in values-headers for key in ('id','label')):
                raise ValueError('Example cell value must not become a TBox class/property: '+e['id'])
            if group=='classes' and re.search(r'(?:19|20)\d{2}',e['id']):
                raise ValueError('A concrete year is an instance value, not a class: '+e['id'])


def normalization_notes(proposal):
    return [{'code':'removed_self_equivalence','property_id':p['id']}
        for group in ('object_properties_upsert','data_properties_upsert') for p in proposal.get(group,[])
        if p['id'] in p.get('equivalent_properties',[])]


def patch_schema(previous, proposal, material, sampled_source=None):
    patch=Patch.model_validate(proposal).model_dump()
    for group in ('object_properties_upsert','data_properties_upsert'):
        for prop in patch[group]:prop['equivalent_properties']=[pid for pid in prop['equivalent_properties'] if pid!=prop['id']]
    if sampled_source is not None: tbox_sample_guard(previous,patch,sampled_source)
    result=deepcopy(previous);ids={x['id'] for v in result.values() for x in v}
    if not set(patch['remove_ids'])<=ids: raise ValueError('Cannot remove unknown schema ID')
    for group in ('classes','object_properties','data_properties','constraints'):
        upserts=patch[group+'_upsert']
        if len({p['id'] for p in upserts})!=len(upserts):raise ValueError('Duplicate upsert ID')
        elements={x['id']:x for x in result[group] if x['id'] not in patch['remove_ids']}
        elements.update({x['id']:x for x in upserts});result[group]=list(elements.values())
    from .temporal_foundation_v6 import active
    if active(previous) and not active(result):
        raise ValueError('Cannot remove the temporal foundation module')
    checked = check_schema(result,material)
    from .schema_compatibility_v6 import require_compatible
    require_compatible(previous, checked)
    return checked


def graph_constraint_issues(schema,graph):
    """Closed-world extraction completeness diagnostics, distinct from OWL inference."""
    entities={e['id']:e for e in graph['entities']};issues=[]
    for e in graph['entities']:
        for c in schema['constraints']:
            if not s.subclass(e['class_id'],c['class_id'],schema):continue
            facts=[f for g in ('object_facts','data_facts') for f in graph[g]
                   if f['subject']==e['id'] and f['predicate']==c.get('property_id')]
            values={f.get('object',f.get('value')) for f in facts};kind=c['kind'];count=c.get('count')
            bad=(kind=='min_cardinality' and len(values)<count or kind=='max_cardinality' and len(values)>count
                 or kind=='exact_cardinality' and len(values)!=count)
            if kind in ('some_values_from','all_values_from'):
                matched=[f for f in facts if s.subclass(entities[f['object']]['class_id'],c['filler_class'],schema)]
                bad=(not matched if kind=='some_values_from' else len(matched)!=len(facts))
            if kind=='disjoint_classes':bad=s.subclass(e['class_id'],c['other_class'],schema)
            if bad:issues.append({'code':'SCHEMA_CONSTRAINT','entity_id':e['id'],'constraint_id':c['id'],
                                  'kind':kind,'found_distinct_values':len(values),'mode':'closed_world_diagnostic'})
    return issues
