"""TBox-only patches, property identity and locally grounded Data Cube reuse."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import re
from typing import Literal
from pathlib import Path
from pydantic import Field
from rdflib import Graph, Namespace, RDF, RDFS, OWL, URIRef
from . import sequential_schema_v4 as s

QB = Namespace('http://purl.org/linked-data/cube#')
QB_PATH = Path('D:/研究生/知识图谱/数据集/qb.ttl')


class ClassDef(s.ClassDef):
    qb_class: Literal['Observation', 'DataSet'] | None = None


class PropertyFields(s.Strict):
    semantic_role: str = Field(min_length=1)
    equivalent_properties: list[str] = Field(default_factory=list)
    qb_role: Literal['measure', 'dimension', 'attribute'] | None = None


class ObjectDef(s.ObjectDef, PropertyFields):
    pass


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
    for c in result['classes']: c.pop('qb_class', None)
    for group in ('object_properties', 'data_properties'):
        for p in result[group]:
            for key in ('semantic_role', 'equivalent_properties', 'qb_role'): p.pop(key, None)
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
            pending.extend(props[current]['equivalent_properties'])
            pending.extend(p['id'] for p in props.values() if current in p['equivalent_properties'])
        groups.append(group)
    return groups


def check_schema(value, material, allow_empty=False):
    schema = Schema.model_validate(value).model_dump()
    ids=[x['id'] for values in schema.values() for x in values]
    if len(ids)!=len(set(ids)):raise ValueError('Schema IDs must be unique across kinds')
    s.check_schema(core_schema(schema), material, allow_empty=allow_empty)
    classes={c['id']:c for c in schema['classes']}
    props={p['id']:p for g in ('object_properties','data_properties') for p in schema[g]}
    kinds={p['id']:g for g in ('object_properties','data_properties') for p in schema[g]}
    for pid,p in props.items():
        for target in p['equivalent_properties']:
            if target==pid or target not in props or signature(p,kinds[pid])!=signature(props[target],kinds[target]):
                raise ValueError('equivalentProperty requires same domain, range/datatype and semantic_role: '+pid+' -> '+target)
            if p['qb_role']!=props[target]['qb_role']:
                raise ValueError('Equivalent properties must have consistent Data Cube roles')
        if p['qb_role']:
            if not any(classes[c].get('qb_class')=='Observation' and s.subclass(p['domain'],c,schema) for c in classes):
                raise ValueError('Data Cube component domain must be an Observation subtype: '+pid)
            if p['qb_role']=='measure' and (kinds[pid]!='data_properties' or p['datatype'] not in ('integer','decimal')):
                raise ValueError('This pipeline supports numeric Data Cube measure properties: '+pid)
            if p['qb_role']=='measure' and p.get('numeric_role')=='identifier':
                raise ValueError('A numeric year/ID is an identifier, not a Data Cube measure: '+pid)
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
                raise ValueError('Quantified restriction requires object property and known filler class')
            if not s.subclass(c['filler_class'],p['range'],schema):
                raise ValueError('Restriction filler must be compatible with property range')
        elif c['count'] is None: raise ValueError('Cardinality restriction needs count')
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


def patch_schema(previous, proposal, material, sampled_source=None):
    patch=Patch.model_validate(proposal).model_dump()
    if sampled_source is not None: tbox_sample_guard(previous,patch,sampled_source)
    result=deepcopy(previous);ids={x['id'] for v in result.values() for x in v}
    if not set(patch['remove_ids'])<=ids: raise ValueError('Cannot remove unknown schema ID')
    for group in ('classes','object_properties','data_properties','constraints'):
        upserts=patch[group+'_upsert']
        if len({p['id'] for p in upserts})!=len(upserts):raise ValueError('Duplicate upsert ID')
        elements={x['id']:x for x in result[group] if x['id'] not in patch['remove_ids']}
        elements.update({x['id']:x for x in upserts});result[group]=list(elements.values())
    return check_schema(result,material)


@lru_cache(maxsize=4)
def _load_qb(path, digest):
    # rdflib parses Turtle locally and never resolves owl:imports here.
    graph=Graph().parse(Path(path),format='turtle')
    needed=[QB.Observation,QB.DataSet,QB.MeasureProperty,QB.DimensionProperty,QB.AttributeProperty]
    if any(not list(graph.triples((term,None,None))) for term in needed):raise ValueError('Local qb.ttl lacks required terms')
    return graph


def local_qb():
    digest=hashlib.sha256(QB_PATH.read_bytes()).hexdigest()
    return _load_qb(str(QB_PATH),digest)


def qb_packet():
    graph=local_qb()
    return {'local_path':str(QB_PATH),'sha256':hashlib.sha256(QB_PATH.read_bytes()).hexdigest(),
        'namespace':str(QB),'classes':[{'term':str(term),'comment':[str(x) for x in graph.objects(term,RDFS.comment)]}
            for term in [QB.Observation,QB.DataSet,QB.MeasureProperty,QB.DimensionProperty,QB.AttributeProperty]],
        'policy':'Reuse only supported observation/measure/dimension/attribute structures; no imports or network; no example individuals'}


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
