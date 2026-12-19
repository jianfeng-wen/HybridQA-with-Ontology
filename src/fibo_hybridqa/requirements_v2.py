"""Evidence-grounded round requirements and conservative function portability checks."""
from collections import Counter
from typing import Literal
from pydantic import Field
from . import sequential_schema_v4 as s


class Need(s.Strict):
    id: str
    kind: Literal['entity', 'relation', 'attribute', 'constraint']
    description: str
    required: bool = True
    evidence: list[s.Evidence] = Field(min_length=1)


class QuerySlot(s.Strict):
    name: str
    kind: Literal['string', 'number', 'boolean']
    query_quote: str = Field(min_length=1)
    description: str


class Requirements(s.Strict):
    task_scope: str
    answer_kind: Literal['text', 'numeric', 'list']
    needs: list[Need] = Field(min_length=1)
    query_slots: list[QuerySlot] = Field(default_factory=list)
    reasoning_pattern: str
    limitations: list[str] = Field(default_factory=list)


class Coverage(s.Strict):
    requirement_id: str
    status: Literal['covered', 'unsupported']
    schema_ids: list[str] = Field(default_factory=list)
    reason: str = Field(min_length=1, max_length=1000)


class Draft(s.Strict):
    schema_patch: s.Patch
    coverage: list[Coverage]


from .judge_v4 import Repair


class RequirementRepair(Repair):
    requirement_coverage: list[Coverage]


def validate_requirements(value, question, material):
    value = Requirements.model_validate(value).model_dump()
    ids = [n['id'] for n in value['needs']]
    if len(ids) != len(set(ids)):
        raise ValueError('Requirement IDs must be unique')
    names = [p['name'] for p in value['query_slots']]
    if len(names) != len(set(names)):
        raise ValueError('Query slot names must be unique')
    for need in value['needs']:
        s.check_evidence(need['evidence'], material)
    for slot in value['query_slots']:
        if slot['query_quote'] not in question:
            raise ValueError('Query slot must quote the original question: '+slot['name'])
    return value


def analyze(client, prompt, task, question, source, cache):
    # Same sampled table/text packet as drafting; no reference answer, no test data.
    from .hybridqa_data import sampled_source
    return s.invoke(client, prompt, {'task_description': task,
        'round_sample': {'question': question, 'sampled_source': sampled_source(source)}},
        Requirements, lambda v: validate_requirements(v, question, s.source_material(source)), cache)


def coverage_report(requirements, schema, coverage):
    """Checks IDs/types only. Semantic coverage remains an LLM claim, not a proof."""
    kinds = {v['id']: k for k, values in schema.items() for v in values}
    indexed = {c['requirement_id']: c for c in coverage}
    expected = {n['id'] for n in requirements['needs']}
    if len(indexed) != len(coverage) or set(indexed) != expected:
        raise ValueError('Declare coverage exactly once for every requirement')
    allowed = {'entity': {'classes'}, 'relation': {'object_properties'},
               'attribute': {'data_properties'},
               'constraint': {'constraints', 'classes', 'object_properties', 'data_properties'}}
    records = []
    for need in requirements['needs']:
        c = indexed[need['id']]
        missing = [i for i in c['schema_ids'] if i not in kinds]
        compatible = any(kinds.get(i) in allowed[need['kind']] for i in c['schema_ids'])
        status = c['status']
        if status == 'covered' and (not c['schema_ids'] or missing or not compatible):
            status = 'invalid_binding'
        if c['status'] == 'unsupported' and (not c['reason'].strip() or c['schema_ids']):
            raise ValueError('Unsupported requirements need a reason and empty schema_ids')
        records.append({**c, 'status': status, 'required': need['required'], 'missing_schema_ids': missing})
    return {'checks': records, 'counts': dict(Counter(c['status'] for c in records)),
            'all_required_covered': all(not c['required'] or c['status'] == 'covered' for c in records),
            'semantics_verified': False}


def validate_draft(value, previous, requirements, material):
    value = Draft.model_validate(value).model_dump()
    schema = s.patch_schema(previous, value['schema_patch'], material)
    report = coverage_report(requirements, schema, value['coverage'])
    if any(c['status'] == 'invalid_binding' for c in report['checks']):
        raise ValueError('Requirement coverage points to absent/wrong-kind Schema elements')
    return value


def portability_report(proposal, graph):
    """Reject literal instance selectors; permit schema IDs and structural constants.

    This is a static guard, not an empirical generalization metric. Concrete test
    arguments are deliberately excluded; they must identify actual fixture data.
    """
    forbidden_ids = {x['id'] for k in ('entities', 'object_facts', 'data_facts') for x in graph.get(k, [])}
    records = []

    def literal_leaves(value):
        if isinstance(value, dict):
            if '$param' in value or '$step' in value:
                return []
            return [x for v in value.values() for x in literal_leaves(v)]
        if isinstance(value, list):
            return [x for v in value for x in literal_leaves(v)]
        return [value]

    def reference(value):
        if not isinstance(value,dict):return False
        if not ('$param' in value or '$step' in value):return False
        if set(value)-{'$param','$step','path'} or ('$param' in value)==('$step' in value):
            return False
        return isinstance(value.get('path',[]),list)

    def query_value(value):
        if value is None:return True
        if isinstance(value,list):
            return all(query_value(v) for v in value)
        return reference(value)

    for fn in proposal['upsert']:
        problems = []
        used = set()

        def refs(value):
            if isinstance(value, dict):
                if '$param' in value:
                    used.add(value['$param'])
                for v in value.values(): refs(v)
            elif isinstance(value, list):
                for v in value: refs(v)

        for step in fn['steps']:
            args = step['arguments']; op = step['operator']; refs(args)
            if step.get('parameter'): used.add(step['parameter'])
            expression = step.get('expression')
            if expression:
                import ast
                used.update(n.id for n in ast.walk(ast.parse(expression, mode='eval')) if isinstance(n, ast.Name))
            # Only identity-bearing arguments: schema IDs and business fields are valid constants.
            for key in ('entity_ids', 'start_entity_ids', 'anchor_ids', 'name_query', 'text_query'):
                for v in literal_leaves(args.get(key)):
                    if v is not None and v != '': problems.append('Literal selector '+step['id']+'.'+key+'; use a typed parameter')
            for key in ('property_filters','primary_key'):
                for field,value in (args.get(key) or {}).items():
                    if not query_value(value):
                        problems.append('Literal filter '+step['id']+'.'+key+'.'+field+'; use a typed parameter')
            for c in args.get('conditions', []):
                fields = ('minimum', 'maximum', 'equals', 'not_equals', 'values', 'anchor_ids')
                for key in fields:
                    if key in c and not query_value(c[key]):
                        if key=='values' and op=='filter_categorical':
                            from .function_specialization_v6 import declared
                            if declared(fn,step,c):continue
                        problems.append('Literal filter '+step['id']+'.'+key+'; use a typed parameter or declare an evidenced fixed_filters categorical specialization')
            if op == 'lookup_entities' and args.get('top_k') == 1:
                problems.append('top_k=1 hides ambiguity; use grounded identity filters')
            if op == 'query_bindings':
                for value in args.get('values',[]):
                    if not query_value(value):
                        problems.append('Literal query selector '+step['id']+'; use a typed parameter')
            for v in literal_leaves(args):
                if isinstance(v, str) and v in forbidden_ids:
                    problems.append('Current graph ID embedded in program: '+v)
        for p in fn['parameters']:
            if p['name'] not in used:
                problems.append('Unused parameter '+p['name'])
            if not p['required'] and p.get('default') is not None:
                problems.append('Instance selector defaults are not portable: '+p['name'])
            if (p.get('slot') or {}).get('enum'):
                problems.append('Query slot enum locks vocabulary; use open typed slots: '+p['name'])
        records.append({'function_id': fn['id'], 'passed': not problems,
                        'issues': sorted(set(problems)), 'empirical_generalization_verified': False})
    return {'functions': records, 'passed': all(r['passed'] for r in records)}


def validate_portability(proposal, graph):
    report = portability_report(proposal, graph)
    if not report['passed']:
        raise ValueError('Function portability check: '+str(report['functions'])[:1800])
    return proposal
