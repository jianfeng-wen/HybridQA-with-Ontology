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
    origin: Literal['explicit', 'modeling_inference', 'system_definition'] = 'modeling_inference'


class ClassDef(Element):
    primary_key: list[list[str]] = Field(default_factory=list)
    parents: list[str] = Field(default_factory=list)


class ObjectDef(Element):
    domain: str
    range: str


class DataDef(Element):
    numeric_role: Literal['quantity', 'identifier', 'scalar', 'unspecified'] = 'unspecified'
    period_path: list[str] = Field(default_factory=list)
    comparison_keys: list[list[str]] = Field(default_factory=list)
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
    rationale: str = Field(min_length=1, max_length=3000)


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


class QuantityUnit(Strict):
    kind: Literal['currency', 'count', 'percent', 'ratio', 'scalar', 'unknown']
    unit: str
    multiplier: str = '1'
    evidence: list[Evidence] = Field(default_factory=list)


class DataFact(Strict):
    unit: QuantityUnit | None = None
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
    action: Literal['query_graph', 'oak_operator', 'extract_runtime_slots', 'calculate', 'call_function', 'finish', 'abstain']
    operator: str | None = None
    bindings: dict[str, str] = Field(default_factory=dict)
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


from .function_models_v4 import (Parameter, FunctionStep, FunctionDef, FunctionTest, FunctionPatch)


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


def evidence_spacing_variants(quote):
    import unicodedata
    value=unicodedata.normalize('NFKC',quote).strip()
    values=[value,re.sub(r'[ \t]+',' ',value)]
    values.append(re.sub(r'\s+([,.;:!?)\]])',r'\1',values[-1]))
    values.append(re.sub(r'([(\[])\s+',r'\1',values[-1]))
    return list(dict.fromkeys(v for v in values if v))


def repair_evidence_spacing(items,material):
    """Repair punctuation-adjacent whitespace only; never paraphrase evidence."""
    audit=[]
    for item in items:
        for evidence in item.get('evidence',[]):
            source=material.get(evidence.get('source_id'))
            quote=evidence.get('quote','')
            if source is None or not quote or quote in source:continue
            repaired=next((value for value in evidence_spacing_variants(quote)
                           if value in source),None)
            if repaired is None:continue
            evidence['quote']=repaired
            audit.append({'item_id':item.get('id'),'source_id':evidence['source_id'],
                'original_quote':quote,'effective_quote':repaired,
                'change':'punctuation_adjacent_whitespace_only'})
    return audit


class LiteralPropertyKindError(ValueError):
    """A datatype token was used where an entity class is required."""
    def __init__(self, properties):
        self.feedback = {'stage': 'schema_validation', 'code': 'literal_range_in_object_properties',
            'property_ids': [p['id'] for p in properties],
            'expected_datatypes': {p['id']: p['range'] for p in properties},
            'instruction': 'These properties point to literal datatypes, not entity classes. '
                'Move EVERY listed property from object_properties_upsert to data_properties_upsert. '
                'Replace range with datatype using expected_datatypes; retain IDs, domain, meaning and '
                'evidence. Remove object-only inverse_properties. Do NOT declare classes named after '
                'datatypes and do not discard the attributes. Return the complete corrected proposal.'}
        super().__init__('LITERAL_PROPERTY_KIND: '+json.dumps(self.feedback))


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
    literal_ranges = [p for p in schema['object_properties']
                      if p['range'] in DATATYPES and p['range'] not in classes]
    if literal_ranges:
        raise LiteralPropertyKindError(literal_ranges)
    for kind in ('object_properties', 'data_properties'):
        for p in schema[kind]:
            if p['domain'] not in classes or (kind == 'object_properties' and p['range'] not in classes):
                missing = [v for v in [p['domain']] + ([p['range']] if kind=='object_properties' else []) if v not in classes]
                raise ValueError('Unknown property domain/range: '+p['id']+' references '+repr(missing)+
                                 '. Declare these classes in classes_upsert with source evidence, or use a known class ID. '+
                                 'Known classes: '+', '.join(sorted(classes)))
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
    parents = {c['id']: list(c['parents'])+list(c.get('equivalent_classes',[])) for c in schema['classes']}
    for c in schema['classes']:
        for other in c.get('equivalent_classes',[]):
            parents.setdefault(other,[]).append(c['id'])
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
    addresses = sorted({v['source_id'].split(':cell:')[0].split(':paragraph:')[0] for e in graph['entities'] for v in e['evidence']})
    instance_ns = Namespace(str(NS)+'instance/'+digest(addresses)[:16]+'/')
    for e in graph['entities']:
        g.add((instance_ns[e['id']], RDF.type, NS[e['class_id']]))
        g.add((instance_ns[e['id']], RDFS.label, RDFLiteral(e['label'])))
    dprops = {p['id']: p for p in schema['data_properties']}
    for f in graph['object_facts']:
        g.add((instance_ns[f['subject']], NS[f['predicate']], instance_ns[f['object']]))
    for f in graph['data_facts']:
        g.add((instance_ns[f['subject']], NS[f['predicate']], RDFLiteral(f['value'], datatype=XSD[dprops[f['predicate']]['datatype']])))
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


class ModelOutputTruncatedError(RuntimeError):
    """Infrastructure output limit: stop unscored instead of emitting an empty KG."""


class ModelResponseValidationError(ValueError):
    """A bounded validation failure with the exact response-cache receipt."""
    def __init__(self, feedback, cache_path, request_key):
        super().__init__('Model response failed validation: '+str(feedback))
        self.cache_path = str(cache_path)
        self.request_key = request_key


def invoke(client, prompt, payload, model, validator, cache):
    config = [client.env.get('OPENAI_MODEL'), client.protocol, client.env.get('OPENAI_BASE_URL'),
              client.env.get('LLM_MAX_TOKENS'), client.env.get('LLM_THINKING')]
    value = {**payload, 'output_schema': model.model_json_schema()}
    key = digest([prompt, value, config])
    path = Path(cache)/(key+'.json')
    feedback, attempts, previous_invalid = None, [], None
    if path.exists():
        record={}
        try:
            record=json.loads(path.read_text(encoding='utf-8'))
            response=model.model_validate(record['response']).model_dump()
            return validator(response),key
        except (ValueError,KeyError,TypeError) as exc:
            feedback=getattr(exc,'feedback','Cached response rejected by current validator: '+str(exc)[:1800])
            previous_invalid=record.get('response')
            save(Path(cache)/('rejected-cache-'+key+'.json'),{'reason':feedback,'response':record.get('response')})
    for attempt_index in range(3):
        from tenacity import Retrying, stop_after_attempt, wait_exponential, retry_if_exception
        budget=int(client.env.get('LLM_TRANSPORT_ATTEMPTS','3'))
        if not 1 <= budget <= 10:raise ValueError('LLM_TRANSPORT_ATTEMPTS must be between 1 and 10')
        def retryable_transport(exc):
            if not isinstance(exc,(httpx.TransportError,APIConnectionError,httpx.HTTPStatusError,APIStatusError)):
                return False
            status=getattr(getattr(exc,'response',None),'status_code',None)
            return status is None or status==429 or status>=500
        def send():
            try:
                return client.complete(prompt,{**value,'validation_feedback':feedback,'previous_invalid_response':previous_invalid})
            except (httpx.TransportError,APIConnectionError,httpx.HTTPStatusError,APIStatusError) as exc:
                attempts.append({'transport_error':type(exc).__name__,
                    'status':getattr(getattr(exc,'response',None),'status_code',None),
                    'validation_attempt':attempt_index+1})
                raise
        try:
            text,usage,stop=Retrying(stop=stop_after_attempt(budget),wait=wait_exponential(multiplier=1,max=30),
                retry=retry_if_exception(retryable_transport),reraise=True,sleep=time.sleep)(send)
        except (httpx.TransportError,APIConnectionError,httpx.HTTPStatusError,APIStatusError) as exc:
            if not retryable_transport(exc):raise
            save(Path(cache)/('failed-'+key+'.json'),{'attempts':attempts,'status':'transport_failed_unscored'})
            count='three' if budget==3 else str(budget)
            raise RuntimeError('Model transport failed after '+count+' attempts: '+type(exc).__name__) from None
        attempt = {'usage': usage, 'finish_reason': stop, 'raw_response': text}
        attempts.append(attempt)
        if stop in ('length','max_tokens'):
            attempt['output_token_budget']=client.env.get('LLM_MAX_TOKENS')
            attempt['validation_error']='Output budget exhausted; incomplete JSON is not a QA result'
            save(Path(cache)/('failed-'+key+'.json'),{'attempts':attempts,'status':'output_truncated_unscored'})
            raise ModelOutputTruncatedError('Model output truncated at budget '+str(client.env.get('LLM_MAX_TOKENS'))+
                '; checkpoint retained without scoring. Inspect the record before increasing budget.')
        response = None
        try:
            if stop != 'stop': raise ValueError('Incomplete model response')
            raw = text.strip()
            if raw.startswith('```'): raw = raw.split('\n', 1)[1].rsplit('```', 1)[0]
            response = model.model_validate(json.loads(raw)).model_dump()
            checked = validator(response)
            save(path, {'response': response, 'attempts': attempts})
            return checked, key
        except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
            feedback = getattr(exc, 'feedback', str(exc)[:2200])
            previous_invalid = response if response is not None else text[:12000]
            attempt['validation_error'] = feedback
    save(Path(cache)/('failed-'+key+'.json'), {'attempts': attempts})
    raise ModelResponseValidationError(feedback, Path(cache)/('failed-'+key+'.json'), key)



# The bridge imports and executes the user's local OAK implementation.
from .oak_runtime_v4 import (patch_functions, function_diff, run_function, test_functions,
                          run_agent, validate_quantities, answer_contract, operator_manifest)
_base_check_schema = check_schema
def check_schema(value, material, allow_empty=False):
    schema = _base_check_schema(value, material, allow_empty)
    objects = {p['id']:p for p in schema['object_properties']}
    data = {p['id']:p for p in schema['data_properties']}
    for cls in schema['classes']:
        for path in cls['primary_key']:
            if not path or len(path)>4:raise ValueError('Primary key paths need 1..4 predicates')
            current=cls['id']
            for index,pid in enumerate(path):
                target=objects.get(pid) or data.get(pid)
                if not target or not subclass(current,target['domain'],schema):
                    raise ValueError('Invalid primary key path on class '+cls['id']+': '+repr(path)+
                        '; step '+pid+' starts at '+current+' but property domain is '+str(target['domain'] if target else 'UNKNOWN')+
                        '. Use a type-compatible path, repair justified inheritance/domain, or remove an unsupported key.')
                if index<len(path)-1:
                    if pid not in objects:raise ValueError('Primary key continuation requires object property')
                    current=target['range']
    for prop in data.values():
        period = prop['period_path']
        for key in prop['comparison_keys']:
            if period and (key == period[:len(key)] or key[-1:] == period[-1:]):
                raise ValueError('Contradictory cross-period schema: period_path is allowed to differ; '
                                 'comparison_keys must NOT require the same period/year. '
                                 'Remove the temporal equality key, retain source-justified basis/scope keys: '+prop['id'])
        for path in ([prop['period_path']] if prop['period_path'] else []) + prop['comparison_keys']:
            if not path or len(path)>4:raise ValueError('Schema binding paths must contain 1..4 predicates')
            current = prop['domain']
            for index,pid in enumerate(path):
                target = objects.get(pid) or data.get(pid)
                if not target or not subclass(current,target['domain'],schema):
                    raise ValueError('Schema binding path predicate has unknown/incompatible domain: '+pid)
                if index<len(path)-1:
                    if pid not in objects:raise ValueError('Only an object property can continue a binding path')
                    current=target['range']
    return schema
_typed_check_graph = check_graph
def check_graph(value, schema, material):
    return validate_quantities(_typed_check_graph(value, schema, material), schema, material)
