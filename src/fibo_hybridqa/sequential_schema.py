"""Domain-unseeded schema patches, typed graph extraction and graph-only ReAct.

Only the JSON/OWL metamodel and generic tools are programmed here. Domain classes
and predicates are generated from the current question and its source evidence.
"""
import ast
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
import httpx
from openai import APIConnectionError, APIStatusError
from rdflib import Graph, Namespace, URIRef, BNode, Literal as RDFLiteral, RDF, RDFS, OWL, XSD

NS = Namespace('https://example.org/sequential-schema/')
DATATYPES = {'string', 'decimal', 'integer', 'date', 'dateTime', 'boolean'}


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Evidence(Strict):
    source_id: str
    quote: str = Field(min_length=1)


class Element(Strict):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    label: str
    description: str
    evidence: list[Evidence] = Field(min_length=1)
    origin: Literal['explicit', 'modeling_inference'] = 'modeling_inference'


class ClassDef(Element):
    parents: list[str] = Field(default_factory=list)


class ObjectDef(Element):
    domain: str
    range: str


class DataDef(Element):
    domain: str
    datatype: Literal['string', 'decimal', 'integer', 'date', 'dateTime', 'boolean']


class ConstraintDef(Element):
    kind: Literal['disjoint_classes', 'min_cardinality', 'max_cardinality']
    class_id: str
    other_class: str | None = None
    property_id: str | None = None
    count: int | None = Field(default=None, ge=0)


class Schema(Strict):
    classes: list[ClassDef] = Field(default_factory=list)
    object_properties: list[ObjectDef] = Field(default_factory=list)
    data_properties: list[DataDef] = Field(default_factory=list)
    constraints: list[ConstraintDef] = Field(default_factory=list)


class Patch(Strict):
    classes_upsert: list[ClassDef] = Field(default_factory=list)
    object_properties_upsert: list[ObjectDef] = Field(default_factory=list)
    data_properties_upsert: list[DataDef] = Field(default_factory=list)
    constraints_upsert: list[ConstraintDef] = Field(default_factory=list)
    remove_ids: list[str] = Field(default_factory=list)
    rationale: str


class Entity(Strict):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    class_id: str
    label: str
    evidence: list[Evidence] = Field(min_length=1)


class ObjectFact(Strict):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    subject: str
    predicate: str
    object: str
    evidence: list[Evidence] = Field(min_length=1)


class DataFact(Strict):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    subject: str
    predicate: str
    value: str
    evidence: list[Evidence] = Field(min_length=1)


class InstanceGraph(Strict):
    entities: list[Entity]
    object_facts: list[ObjectFact]
    data_facts: list[DataFact]
    issues: list[str] = Field(default_factory=list)


class Answer(Strict):
    kind: Literal['numeric', 'text', 'list']
    value: str | int | float | list[str]


class Action(Strict):
    action: Literal['query_graph', 'calculate', 'call_function', 'finish', 'abstain']
    class_id: str | None = None
    property_id: str | None = None
    subject_id: str | None = None
    text: str | None = None
    expression: str | None = None
    fact_ids: list[str] = Field(default_factory=list)
    answer: Answer | None = None
    support: list[str] = Field(default_factory=list)
    result_id: str | None = None
    reason: str | None = None
    function_id: str | None = None
    arguments: dict = Field(default_factory=dict)


class SchemaIssue(Strict):
    target_kind: Literal['class', 'object_property', 'data_property', 'constraint']
    target_id: str | None = None
    problem: str
    proposed_change: str
    evidence: list[Evidence] = Field(min_length=1)


class Diagnosis(Strict):
    diagnosis: str
    repair_needed: bool
    schema_issues: list[SchemaIssue]
    function_issues: list['FunctionIssue'] = Field(default_factory=list)
    other_issues: list[str]


class FunctionIssue(Strict):
    target_id: str | None = None
    problem: str
    proposed_change: str
    evidence: list[Evidence] = Field(min_length=1)


class Parameter(Strict):
    name: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    kind: Literal['fact', 'number', 'schema_element']
    class_id: str | None = None
    property_id: str | None = None
    description: str


class FunctionStep(Strict):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')
    operator: Literal['lookup_fact', 'lookup_schema', 'calculate']
    parameter: str | None = None
    expression: str | None = None


class FunctionDef(Element):
    parameters: list[Parameter]
    steps: list[FunctionStep] = Field(min_length=1)
    output_step: str
    output_kind: Literal['numeric', 'text']
    schema_dependencies: list[str]


class FunctionTest(Strict):
    function_id: str
    arguments: dict
    purpose: str


class FunctionPatch(Strict):
    upsert: list[FunctionDef] = Field(default_factory=list)
    remove_ids: list[str] = Field(default_factory=list)
    tests: list[FunctionTest] = Field(default_factory=list)
    rationale: str


class KernelPatch(Strict):
    schema_patch: Patch
    function_patch: FunctionPatch


Diagnosis.model_rebuild()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def source_material(source):
    result = {c['id']: c['raw_text'] for c in source['table']['cells']}
    result.update({p['id']: p['text'] for p in source['paragraphs']})
    return result


def sampled_source(source, sample_count=3):
    rows = {}
    for cell in source['table']['cells']:
        rows.setdefault(cell['row'], []).append({'source_id': cell['id'], 'column': cell['column'], 'text': cell['raw_text']})
    def numeric(text):
        text = text.strip()
        if re.fullmatch(r'(19|20)\d{2}', text):
            return False
        return bool(re.fullmatch(r'[$£€]?\s*\(?[-+−]?[\d,]+(?:\.\d+)?\)?\s*%?', text))
    data_rows = [r for r, cells in rows.items() if any(c['column'] > 0 and numeric(c['text']) for c in cells)]
    first = min(data_rows) if data_rows else min(2, len(rows))
    if len(data_rows) <= sample_count:
        selected = data_rows
    else:
        selected = [data_rows[round(i*(len(data_rows)-1)/(sample_count-1))] for i in range(sample_count)]
    return {'context_id': source['context_id'],
            'column_header_rows': [{'row': r, 'cells': cells} for r, cells in rows.items() if r < first],
            'row_headers': [{'row': r, **c} for r, cells in rows.items() if r >= first for c in cells if c['column'] == 0 and c['text'].strip()],
            'sample_rows': [{'row': r, 'cells': rows[r]} for r in selected],
            'paragraphs': [{'source_id': p['id'], 'text': p['text']} for p in source['paragraphs']],
            'sampling': {'policy': 'first_middle_last_numeric_rows', 'selected_rows': selected,
                         'total_data_rows': len(data_rows), 'sample_count': len(selected)}}


def check_evidence(items, material):
    for e in items:
        if e['source_id'] not in material or not e['quote'].strip() or e['quote'] not in material[e['source_id']]:
            raise ValueError('Evidence is not an exact original substring: '+e['source_id'])


def check_schema(schema, material, allow_empty=False):
    schema = Schema.model_validate(schema).model_dump()
    entries = [x for values in schema.values() for x in values]
    ids = [x['id'] for x in entries]
    if len(ids) != len(set(ids)):
        raise ValueError('Schema IDs must be unique across kinds')
    classes = {x['id']: x for x in schema['classes']}
    properties = {x['id']: x for k in ('object_properties', 'data_properties') for x in schema[k]}
    if not classes and not allow_empty:
        raise ValueError('A nonempty learned schema is required')
    for x in entries:
        check_evidence(x['evidence'], material)
    for x in classes.values():
        if any(p not in classes or p == x['id'] for p in x['parents']):
            raise ValueError('Unknown/self parent class')
    for kind in ('object_properties', 'data_properties'):
        for p in schema[kind]:
            if p['domain'] not in classes or (kind == 'object_properties' and p['range'] not in classes):
                raise ValueError('Unknown property domain/range')
    for c in schema['constraints']:
        if c['class_id'] not in classes:
            raise ValueError('Unknown constrained class')
        if c['kind'] == 'disjoint_classes':
            if c['other_class'] not in classes or c['other_class'] == c['class_id']:
                raise ValueError('Disjoint constraint requires another known class')
        elif c['property_id'] not in properties or c['count'] is None:
            raise ValueError('Cardinality requires a known property and nonnegative count')
    return schema


def patch_schema(previous, proposal, material):
    patch = Patch.model_validate(proposal).model_dump()
    result = deepcopy(previous)
    all_ids = {x['id'] for values in result.values() for x in values}
    if not set(patch['remove_ids']) <= all_ids:
        raise ValueError('Cannot remove an unknown schema ID')
    for kind in ('classes', 'object_properties', 'data_properties', 'constraints'):
        upserts = patch[kind+'_upsert']
        if len({x['id'] for x in upserts}) != len(upserts):
            raise ValueError('Duplicate upsert ID')
        values = {x['id']: x for x in result[kind] if x['id'] not in patch['remove_ids']}
        values.update({x['id']: x for x in upserts})
        result[kind] = list(values.values())
    return check_schema(result, material)


def schema_diff(before, after):
    result = {}
    for kind in ('classes', 'object_properties', 'data_properties', 'constraints'):
        old, new = ({x['id']: x for x in s[kind]} for s in (before, after))
        result[kind] = {'added': sorted(new.keys()-old.keys()), 'removed': sorted(old.keys()-new.keys()),
                        'modified': sorted(k for k in new.keys() & old.keys() if new[k] != old[k]),
                        'semantic_modified': sorted(k for k in new.keys() & old.keys()
                                                    if {a:b for a,b in new[k].items() if a not in {'evidence','origin'}}
                                                    != {a:b for a,b in old[k].items() if a not in {'evidence','origin'}})}
    return result


def export_schema(schema, path):
    g = Graph()
    g.bind('s', NS)
    g.add((URIRef(str(NS).rstrip('/')), RDF.type, OWL.Ontology))
    for c in schema['classes']:
        g.add((NS[c['id']], RDF.type, OWL.Class))
        g.add((NS[c['id']], RDFS.label, RDFLiteral(c['label'])))
        for p in c['parents']:
            g.add((NS[c['id']], RDFS.subClassOf, NS[p]))
    for kind, rdf_type in [('object_properties', OWL.ObjectProperty), ('data_properties', OWL.DatatypeProperty)]:
        for p in schema[kind]:
            g.add((NS[p['id']], RDF.type, rdf_type))
            g.add((NS[p['id']], RDFS.label, RDFLiteral(p['label'])))
            g.add((NS[p['id']], RDFS.domain, NS[p['domain']]))
            g.add((NS[p['id']], RDFS.range, NS[p['range']] if kind == 'object_properties' else XSD[p['datatype']]))
    for c in schema['constraints']:
        if c['kind'] == 'disjoint_classes':
            g.add((NS[c['class_id']], OWL.disjointWith, NS[c['other_class']]))
        else:
            node = BNode()
            g.add((NS[c['class_id']], RDFS.subClassOf, node))
            g.add((node, RDF.type, OWL.Restriction))
            g.add((node, OWL.onProperty, NS[c['property_id']]))
            pred = OWL.minCardinality if c['kind'] == 'min_cardinality' else OWL.maxCardinality
            g.add((node, pred, RDFLiteral(c['count'], datatype=XSD.nonNegativeInteger)))
    g.serialize(path, format='xml')
    return g


def subclass(child, parent, schema):
    parents = {c['id']: c['parents'] for c in schema['classes']}
    todo, seen = [child], set()
    while todo:
        c = todo.pop()
        if c == parent:
            return True
        if c not in seen:
            seen.add(c)
            todo.extend(parents.get(c, []))
    return False


def checked_literal(value, datatype):
    if datatype in {'decimal', 'integer'}:
        d = Decimal(value)
        if not d.is_finite() or (datatype == 'integer' and d != d.to_integral_value()):
            raise ValueError('Invalid numeric literal')
    elif datatype == 'boolean' and value not in {'true', 'false', '1', '0'}:
        raise ValueError('Invalid boolean literal')
    elif datatype in {'date', 'dateTime'}:
        from datetime import date, datetime
        (date.fromisoformat if datatype == 'date' else datetime.fromisoformat)(value.replace('Z', '+00:00'))
    return value


def check_graph(value, schema, material):
    graph = InstanceGraph.model_validate(value).model_dump()
    entities = {e['id']: e for e in graph['entities']}
    classes = {c['id'] for c in schema['classes']}
    props = {p['id']: p for k in ('object_properties', 'data_properties') for p in schema[k]}
    op_ids = {p['id'] for p in schema['object_properties']}
    dp_ids = {p['id'] for p in schema['data_properties']}
    ids = [x['id'] for k in ('entities', 'object_facts', 'data_facts') for x in graph[k]]
    if len(ids) != len(set(ids)):
        raise ValueError('Instance/fact IDs must be unique')
    for entity in graph['entities']:
        if entity['class_id'] not in classes:
            raise ValueError('Entity class absent from schema')
        check_evidence(entity['evidence'], material)
    for kind in ('object_facts', 'data_facts'):
        for f in graph[kind]:
            if f['subject'] not in entities or f['predicate'] not in (op_ids if kind == 'object_facts' else dp_ids):
                raise ValueError('Unknown subject or wrong predicate kind')
            p = props[f['predicate']]
            if not subclass(entities[f['subject']]['class_id'], p['domain'], schema):
                raise ValueError('Subject incompatible with property domain: '+f['id'])
            if kind == 'object_facts':
                if f['object'] not in entities or not subclass(entities[f['object']]['class_id'], p['range'], schema):
                    raise ValueError('Object incompatible with property range: '+f['id'])
            else:
                checked_literal(f['value'], p['datatype'])
            check_evidence(f['evidence'], material)
    return graph


def quarantine_graph(value, schema, material):
    """Keep valid facts; never accept a wrong domain/range to make a run pass."""
    raw = InstanceGraph.model_validate(value).model_dump()
    ids = [x['id'] for k in ('entities', 'object_facts', 'data_facts') for x in raw[k]]
    if len(ids) != len(set(ids)):
        raise ValueError('Instance/fact IDs must be unique')
    clean = {'entities': [], 'object_facts': [], 'data_facts': [], 'issues': list(raw['issues'])}
    rejected = []
    for entity in raw['entities']:
        try:
            check_graph({'entities': [entity], 'object_facts': [], 'data_facts': []}, schema, material)
            clean['entities'].append(entity)
        except (ValueError, KeyError, InvalidOperation) as exc:
            rejected.append({'kind': 'entity', 'item': entity, 'reason': str(exc)[:400]})
    for kind in ('object_facts', 'data_facts'):
        for fact in raw[kind]:
            candidate = {'entities': clean['entities'], 'object_facts': [], 'data_facts': [], kind: [fact]}
            try:
                check_graph(candidate, schema, material)
                clean[kind].append(fact)
            except (ValueError, KeyError, InvalidOperation) as exc:
                rejected.append({'kind': kind, 'item': fact, 'reason': str(exc)[:400]})
    clean['issues'].extend('Quarantined '+x['item']['id']+': '+x['reason'] for x in rejected)
    clean = check_graph(clean, schema, material)
    clean['quarantined'] = rejected
    return clean


def export_graph(schema, graph, path):
    g = Graph()
    g.bind('s', NS)
    for e in graph['entities']:
        g.add((NS['instance/'+e['id']], RDF.type, NS[e['class_id']]))
        g.add((NS['instance/'+e['id']], RDFS.label, RDFLiteral(e['label'])))
    dprops = {p['id']: p for p in schema['data_properties']}
    for f in graph['object_facts']:
        g.add((NS['instance/'+f['subject']], NS[f['predicate']], NS['instance/'+f['object']]))
    for f in graph['data_facts']:
        g.add((NS['instance/'+f['subject']], NS[f['predicate']], RDFLiteral(f['value'], datatype=XSD[dprops[f['predicate']]['datatype']])))
    g.serialize(path, format='turtle')
    return g


def calculate(expression, env):
    tree = ast.parse(expression, mode='eval')
    used = set()
    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError('Unknown/unobserved numeric fact')
            used.add(node.id)
            return Decimal(env[node.id])
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = Decimal(str(node.value))
            if value not in {Decimal(x) for x in (0, 1, 100, 1000, 1000000, 1000000000)}:
                raise ValueError('Use observed fact IDs instead of numeric constants')
            return value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = visit(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add): return left+right
            if isinstance(node.op, ast.Sub): return left-right
            if isinstance(node.op, ast.Mult): return left*right
            if isinstance(node.op, ast.Div): return left/right
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {'sum', 'min', 'max', 'count'} and not node.keywords:
            values = [visit(x) for x in node.args]
            if not values: raise ValueError('Function requires operands')
            if node.func.id == 'count': return Decimal(len(values))
            if node.func.id == 'sum': return sum(values, Decimal(0))
            return (min if node.func.id == 'min' else max)(values)
        raise ValueError('Unsupported expression node')
    answer = visit(tree)
    if not used or not answer.is_finite():
        raise ValueError('Calculation must use finite observed operands')
    return str(answer), sorted(used)


def invoke(client, prompt, payload, model, validator, cache):
    config = [client.env.get('OPENAI_MODEL'), client.protocol, client.env.get('OPENAI_BASE_URL'),
              client.env.get('LLM_MAX_TOKENS'), client.env.get('LLM_THINKING')]
    value = {**payload, 'output_schema': model.model_json_schema()}
    key = digest([prompt, value, config])
    path = Path(cache)/(key+'.json')
    if path.exists():
        record = json.loads(path.read_text(encoding='utf-8'))
        response = model.model_validate(record['response']).model_dump()
        return validator(response), key
    feedback, attempts = None, []
    for attempt_index in range(3):
        try:
            text, usage, stop = client.complete(prompt, {**value, 'validation_feedback': feedback})
        except (httpx.TransportError, APIConnectionError, httpx.HTTPStatusError, APIStatusError) as exc:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
            if status is not None and status != 429 and status < 500:
                raise
            attempts.append({'transport_error': type(exc).__name__, 'status': status})
            if attempt_index == 2:
                save(Path(cache)/('failed-'+key+'.json'), {'attempts': attempts})
                raise RuntimeError('Model transport failed after three attempts: '+type(exc).__name__) from None
            time.sleep(attempt_index+1)
            continue
        attempt = {'usage': usage, 'finish_reason': stop, 'raw_response': text}
        attempts.append(attempt)
        try:
            if stop != 'stop': raise ValueError('Incomplete model response')
            raw = text.strip()
            if raw.startswith('```'): raw = raw.split('\n', 1)[1].rsplit('```', 1)[0]
            response = model.model_validate(json.loads(raw)).model_dump()
            checked = validator(response)
            save(path, {'response': response, 'attempts': attempts})
            return checked, key
        except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
            feedback = str(exc)[:2200]
            attempt['validation_error'] = feedback
    save(Path(cache)/('failed-'+key+'.json'), {'attempts': attempts})
    raise ValueError('Model response failed validation: '+str(feedback))


def patch_functions(previous, proposal, schema, material):
    patch = FunctionPatch.model_validate(proposal).model_dump()
    values = {f['id']: f for f in previous}
    if not set(patch['remove_ids']) <= values.keys():
        raise ValueError('Unknown removed function')
    for key in patch['remove_ids']:
        del values[key]
    if len({f['id'] for f in patch['upsert']}) != len(patch['upsert']):
        raise ValueError('Duplicate function upsert')
    values.update({f['id']: f for f in patch['upsert']})
    classes = {c['id'] for c in schema['classes']}
    dprops = {p['id']: p for p in schema['data_properties']}
    schema_ids = {e['id'] for items in schema.values() for e in items}
    for f in values.values():
        check_evidence(f['evidence'], material)
        if not set(f['schema_dependencies']) <= schema_ids:
            raise ValueError('Function has stale/unknown schema dependencies: '+f['id'])
        parameters = {p['name']: p for p in f['parameters']}
        if len(parameters) != len(f['parameters']):
            raise ValueError('Duplicate function parameter')
        for p in parameters.values():
            if p['kind'] == 'number' and (p['class_id'] or p['property_id']):
                raise ValueError('Numeric parameter cannot declare fact types')
            if p['class_id'] and p['class_id'] not in classes:
                raise ValueError('Unknown parameter class')
            if p['property_id'] and p['property_id'] not in (schema_ids if p['kind'] == 'schema_element' else dprops):
                raise ValueError('Unknown parameter property/type')
            if p['kind'] == 'fact' and p['class_id'] and p['property_id'] and not subclass(p['class_id'], dprops[p['property_id']]['domain'], schema):
                raise ValueError('Parameter class/property types incompatible')
        available = {p['name'] for p in f['parameters'] if p['kind'] == 'number'}
        seen, lookups = set(), 0
        for step in f['steps']:
            if step['id'] in seen or step['id'] in parameters:
                raise ValueError('Function step IDs must be unique and not parameter names')
            if step['operator'] in {'lookup_fact', 'lookup_schema'}:
                required_kind = 'fact' if step['operator'] == 'lookup_fact' else 'schema_element'
                if step['parameter'] not in parameters or parameters[step['parameter']]['kind'] != required_kind:
                    raise ValueError('Lookup parameter kind does not match operator')
                lookups += 1
            else:
                if not step['expression']:
                    raise ValueError('Calculate step needs expression')
                tree = ast.parse(step['expression'], mode='eval')
                used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}-{'sum', 'min', 'max', 'count'}
                if not used <= available:
                    raise ValueError('Function expression references unknown/later steps')
            seen.add(step['id'])
            available.add(step['id'])
        if f['output_step'] not in seen or not lookups:
            raise ValueError('Function must return a step and consume observed facts')
    return list(values.values()), patch['tests']


def function_diff(before, after):
    old, new = ({x['id']: x for x in values} for values in (before, after))
    return {'added': sorted(new.keys()-old.keys()), 'removed': sorted(old.keys()-new.keys()),
            'modified': sorted(k for k in old.keys() & new.keys()
                               if {a:b for a,b in old[k].items() if a not in {'evidence','origin'}}
                               != {a:b for a,b in new[k].items() if a not in {'evidence','origin'}})}


def run_function(function, arguments, schema, graph, observed=None):
    params = {p['name']: p for p in function['parameters']}
    if set(arguments) != set(params):
        raise ValueError('Function argument names must exactly match signature')
    facts = {f['id']: f for f in graph['data_facts']}
    entities = {e['id']: e for e in graph['entities']}
    numbers, fact_args, schema_args = {}, {}, {}
    elements = {x['id']: x for values in schema.values() for x in values}
    for name, p in params.items():
        value = arguments[name]
        if p['kind'] == 'number':
            d = Decimal(str(value))
            if not d.is_finite() or d not in {Decimal(x) for x in (0, 1, 100, 1000, 1000000, 1000000000)}:
                raise ValueError('Numeric parameters are standard scales only; use observed facts for other values')
            numbers[name] = str(d)
        elif p['kind'] == 'schema_element':
            if value not in elements:
                raise ValueError('Unknown schema element argument')
            if p['class_id'] and value != p['class_id']:
                raise ValueError('Schema argument does not match declared class')
            if p['property_id'] and value != p['property_id']:
                raise ValueError('Schema argument does not match declared property')
            schema_args[name] = value
        else:
            if not isinstance(value, str) or value not in facts or (observed is not None and value not in observed):
                raise ValueError('Function fact argument is unknown/unobserved')
            fact = facts[value]
            if p['property_id'] and fact['predicate'] != p['property_id']:
                raise ValueError('Function fact predicate violates typed signature')
            if p['class_id'] and not subclass(entities[fact['subject']]['class_id'], p['class_id'], schema):
                raise ValueError('Function fact subject violates typed signature')
            fact_args[name] = value
    values, supports = dict(numbers), {}
    for step in function['steps']:
        if step['operator'] == 'lookup_fact':
            fid = fact_args[step['parameter']]
            values[step['id']] = facts[fid]['value']
            supports[step['id']] = {fid}
        elif step['operator'] == 'lookup_schema':
            sid = schema_args[step['parameter']]
            values[step['id']] = elements[sid]['description']
            supports[step['id']] = {'schema:'+sid}
        else:
            value, used = calculate(step['expression'], values)
            values[step['id']] = value
            supports[step['id']] = set().union(*(supports.get(k, set()) for k in used))
    output = values[function['output_step']]
    if function['output_kind'] == 'numeric' and not Decimal(output).is_finite():
        raise ValueError('Invalid function numeric output')
    proof = supports[function['output_step']]
    if not proof: raise ValueError('Function output must depend on observed facts')
    return {'value': output, 'kind': function['output_kind'], 'fact_ids': sorted(proof), 'function_id': function['id']}


def test_functions(library, tests, schema, graph):
    lookup = {f['id']: f for f in library}
    results = []
    for test in tests:
        try:
            if test['function_id'] not in lookup:
                raise ValueError('Test references unknown function')
            result = run_function(lookup[test['function_id']], test['arguments'], schema, graph)
            results.append({**test, 'status': 'passed', 'result': result})
        except Exception as exc:
            results.append({**test, 'status': 'failed', 'error': str(exc)[:500]})
    tested_ids = {r['function_id'] for r in results}
    available = {fid for fid in tested_ids if all(r['status'] == 'passed' for r in results if r['function_id'] == fid)}
    return results, [f for f in library if f['id'] in available]


def run_agent(client, prompt, question, schema, graph, cache, max_turns=5, functions=None):
    entities = {e['id']: e for e in graph['entities']}
    facts = {f['id']: f for k in ('object_facts', 'data_facts') for f in graph[k]}
    props = {p['id']: p for k in ('object_properties', 'data_properties') for p in schema[k]}
    schema_proofs = {'schema:'+x['id']: x['evidence'] for values in schema.values() for x in values}
    numeric = {f['id']: f['value'] for f in graph['data_facts'] if props[f['predicate']]['datatype'] in {'integer', 'decimal'}}
    observed, results, trace = set(), {}, []
    queried = False
    def packed(f):
        return {**f, 'subject_label': entities[f['subject']]['label'],
                'property_label': props[f['predicate']]['label'],
                **({'object_label': entities[f['object']]['label']} if 'object' in f else {})}
    for turn in range(max_turns):
        packet = {'question': question, 'schema': schema,
                  'entity_catalog': graph['entities'], 'recent_steps': trace[-3:], 'results': results,
                  'graph_issues': graph['issues'], 'available_functions': functions or []}
        response, key = invoke(client, prompt, packet, Action, lambda x: x, cache)
        action = Action.model_validate(response)
        event = {'turn': turn+1, 'action': response, 'request_key': key}
        trace.append(event)
        try:
            if action.action == 'query_graph':
                if action.class_id and action.class_id not in {c['id'] for c in schema['classes']}:
                    raise ValueError('Unknown class ID')
                if action.property_id and action.property_id not in props:
                    raise ValueError('Unknown property ID')
                if action.subject_id and action.subject_id not in entities:
                    raise ValueError('Unknown entity ID')
                selected = []
                for f in facts.values():
                    if action.subject_id and f['subject'] != action.subject_id: continue
                    if action.property_id and f['predicate'] != action.property_id: continue
                    if action.class_id and not subclass(entities[f['subject']]['class_id'], action.class_id, schema): continue
                    row = packed(f)
                    if action.text and action.text.casefold() not in json.dumps(row, ensure_ascii=False).casefold(): continue
                    selected.append(row)
                observed.update(f['id'] for f in selected[:60])
                queried = True
                event['observation'] = {'facts': selected[:60], 'total_matches': len(selected)}
            elif action.action == 'call_function':
                lookup = {f['id']: f for f in (functions or [])}
                if action.function_id not in lookup:
                    raise ValueError('Function unavailable or not tested on this graph')
                result = run_function(lookup[action.function_id], action.arguments, schema, graph, observed)
                observed.update(k for k in result['fact_ids'] if k in schema_proofs)
                rid = 'result'+str(turn+1)
                results[rid] = result
                event['observation'] = {'result_id': rid, **result}
            elif action.action == 'calculate':
                if not action.fact_ids or not set(action.fact_ids) <= observed & numeric.keys():
                    raise ValueError('Calculation requires observed numeric fact IDs')
                value, used = calculate(action.expression or '', {k: numeric[k] for k in action.fact_ids})
                rid = 'result'+str(turn+1)
                results[rid] = {'value': value, 'fact_ids': used, 'expression': action.expression}
                event['observation'] = {'result_id': rid, **results[rid]}
            elif action.action == 'abstain':
                return {'events': trace, 'answer': None, 'abstained': True, 'reason': action.reason, 'support': []}
            else:
                support = set(action.support)
                if not queried or not action.answer or not support or not support <= observed:
                    raise ValueError('Finish requires query_graph and observed evidence facts')
                answer = action.answer.model_dump()
                if answer.get('kind') not in {'numeric', 'text', 'list'} or answer.get('value') is None:
                    raise ValueError('Invalid answer shape')
                if answer['kind'] == 'numeric':
                    value = Decimal(str(answer['value']))
                    if action.result_id:
                        if action.result_id not in results or value != Decimal(results[action.result_id]['value']):
                            raise ValueError('Answer must match calculation result')
                        support.update(results[action.result_id]['fact_ids'])
                    elif not any(k in numeric and value == Decimal(numeric[k]) for k in support):
                        raise ValueError('Numeric answer needs matching fact or result_id')
                evidence = [e for k in sorted(support) for e in (schema_proofs[k] if k in schema_proofs else facts[k]['evidence'])]
                return {'events': trace, 'answer': answer, 'abstained': False, 'support': sorted(support), 'evidence': evidence}
        except (ValueError, KeyError, InvalidOperation, ZeroDivisionError, SyntaxError) as exc:
            event['observation'] = {'error': str(exc)[:600]}
    return {'events': trace, 'answer': None, 'abstained': False, 'reason': 'turn_budget_exhausted', 'support': []}
