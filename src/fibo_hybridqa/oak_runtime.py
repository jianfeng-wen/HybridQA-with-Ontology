"""Source-grounded bridge to the bundled OAK reproduction operators.

No domain classes, gold answers, or financial predicates are defined here.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re


def api():
    from . import sequential_schema_v2 as s
    return s


def oak():
    """Use the project-local reproduction; independent of sibling repositories."""
    from ._vendor.oak import operators
    return operators


PUBLIC = ('lookup_entities', 'traverse_relations', 'project_properties', 'filter_categorical',
          'filter_numeric', 'filter_set_overlap', 'filter_relation_connected', 'aggregate_values')


def operator_manifest():
    module = oak()
    root = Path(module.__file__).parent
    return {'implementation': str(root), 'public_graph_operators': list(PUBLIC),
            'slot_operator': 'extract_runtime_slots',
            'sha256': {n: hashlib.sha256((root/n).read_bytes()).hexdigest()
                       for n in ('operators.py', 'core.py', 'slots.py', 'expressions.py')}}


def answer_contract():
    return {'numeric': 'BASE UNITS, percentages as fractions; unit metadata is mandatory for quantities.',
            'scoring': 'Official TAT-QA scorer receives prediction scale empty. Never call raw millions correct.',
            'repair': 'Missing/wrong source unit or wrong formula is a schema/function/build failure, not formatting.',
            'evidence': 'Every answer must depend on source facts. Preserve intervals as intervals; no invented midpoint.',
            'test': 'Never inspect test reference answers; no test-time schema/function edits.'}


def validate_quantities(graph, schema, material):
    props = {p['id']: p for p in schema['data_properties']}
    for f in graph['data_facts']:
        if f['predicate'] not in props:
            # The typed graph validator quarantines unknown predicates with the
            # actual schema error. Unit validation must not hide it as a KeyError.
            continue
        p = props[f['predicate']]
        unit = f.get('unit')
        if p['datatype'] not in ('integer', 'decimal'):
            if unit:
                raise ValueError('Only numeric facts may carry a quantity unit')
            continue
        if not unit:
            raise ValueError(f"Numeric fact {f['id']} requires unit metadata (identifier uses scalar multiplier 1)")
        mult = Decimal(unit['multiplier'])
        if mult not in {Decimal('0.01'), Decimal(1), Decimal(1000), Decimal(1000000), Decimal(1000000000)}:
            raise ValueError('Unsupported scale; use evidenced standard multiplier')
        if unit['kind'] == 'unknown':
            continue  # Retain source value, but runtime refuses arithmetic on it.
        api().check_evidence(unit['evidence'], material)
        quotes = ' '.join(e['quote'] for e in unit['evidence']).casefold()
        currency = r'(?:[$£€¥]|\b(?:usd|eur|gbp|aud|cad|nzd|hkd|sgd))\s*'
        amount = r'(?:[-+]?\d[\d,.]*\s*)?'
        patterns = {Decimal(1000): r'thousand|\b000s?\b|'+currency+amount+r'k\b',
                    Decimal(1000000): r'million|\bmn\b|'+currency+amount+r'm\b',
                    Decimal(1000000000): r'billion|\bbn\b|'+currency+amount+r'b\b',
                    Decimal('.01'): r'%|per[\s-]*cent'}
        if mult in patterns and not re.search(patterns[mult], quotes):
            raise ValueError(f"Scale {mult} lacks explicit matching source unit evidence")
        if unit['kind'] in ('currency', 'count') and not unit['evidence']:
            raise ValueError('Currency/count unit must have source evidence; unknown is preferable to guessing')
        if unit['kind'] == 'percent' and mult != Decimal('.01'):
            raise ValueError('Reported percent must use multiplier 0.01')
        if p.get('numeric_role') == 'quantity' and unit['kind'] == 'scalar':
            raise ValueError('Schema quantity cannot silently become a dimensionless scalar')
        if p.get('numeric_role') == 'identifier' and (unit['kind']!='scalar' or mult!=1):
            raise ValueError('Schema numeric identifier/year must be scalar multiplier 1, never currency/count scale')
        dimensionless = (unit['kind'] in ('scalar','ratio') and mult==1) or (unit['kind']=='percent' and mult==Decimal('.01'))
        if p.get('numeric_role') == 'scalar' and not dimensionless:
            raise ValueError('Schema scalar '+f['id']+' ('+f['predicate']+') requires dimensionless units '
                             '(scalar/ratio multiplier 1, or source-evidenced percent multiplier 0.01)')
    return graph


def numeric_value(fact):
    unit = fact.get('unit')
    if not unit or unit['kind'] == 'unknown':
        raise ValueError('Unknown source unit: extract or repair source-evidenced units before arithmetic')
    value = Decimal(fact['value']) * Decimal(unit['multiplier'])
    if not value.is_finite():
        raise ValueError('Nonfinite source number')
    return str(value)


def graph_adapter(schema, graph):
    """Preserve each fact identity; multiple values never overwrite one another."""
    props = {p['id']: p for p in schema['data_properties']}
    nodes = {e['id']: {'id': e['id'], 'type': e['class_id'],
             'properties': {}, '_support_ids': ['entity:'+e['id']]} for e in graph['entities']}
    for f in graph['data_facts']:
        value = f['value']
        if props[f['predicate']]['datatype'] in ('integer', 'decimal'):
            try:
                value = float(numeric_value(f))
            except ValueError:
                value = None  # Cannot accidentally aggregate a reported amount of unknown scale.
        node = nodes[f['subject']]
        key = f['predicate']
        if key in node['properties']:
            old = node['properties'][key]
            node['properties'][key] = old+[value] if isinstance(old, list) else [old, value]
        else:
            node['properties'][key] = value
        node['_support_ids'].append(f['id'])
    for e in graph['entities']:
        nodes[e['id']]['properties'].setdefault('name', e['label'])
    edges = []
    for f in graph['object_facts']:
        edges.append({'id': f['id'], 'source': f['subject'], 'target': f['object'], 'type': f['predicate']})
    return {'entities': list(nodes.values()), 'relations': edges}


def dispatch(operator, arguments, schema, graph):
    if operator not in PUBLIC:
        raise ValueError('Unknown OAK operator: '+str(operator))
    args = deepcopy(arguments)
    adapted = graph_adapter(schema, graph)
    classes = {c['id'] for c in schema['classes']}
    predicates = {p['id'] for p in schema['object_properties']}
    dprops = {p['id'] for p in schema['data_properties']} | {'name'}
    if operator == 'lookup_entities':
        wanted = args.get('entity_types')
        if wanted:
            if not set(wanted) <= classes:
                raise ValueError('Unknown schema class in lookup')
            args['entity_types'] = sorted(c for c in classes if any(api().subclass(c, p, schema) for p in wanted))
        if not set(args.get('property_filters') or {}) <= dprops:
            raise ValueError('Unknown property filter')
    if operator == 'traverse_relations' and args.get('relation_types') is not None:
        if not set(args['relation_types']) <= predicates:
            raise ValueError('Unknown schema relation')
    if operator == 'project_properties' and not set(args.get('property_names', [])) <= dprops:
        raise ValueError('Unknown projection property')
    if operator in ('lookup_entities', 'traverse_relations', 'filter_relation_connected'):
        args['graph'] = adapted
    result = getattr(oak(), operator)(**args)
    support = set()
    entity_index = {e['id']: e for e in adapted['entities']}
    def collect(value):
        if isinstance(value, dict):
            if value.get('id') in entity_index:
                support.update(entity_index[value['id']]['_support_ids'])
            if all(k in value for k in ('source', 'target', 'type', 'id')):
                support.add(value['id'])
            for child in value.values(): collect(child)
        elif isinstance(value, list):
            for child in value: collect(child)
    collect(result)
    return result, support


def resolve(value, parameters, steps):
    if isinstance(value, dict):
        if '$param' in value or '$step' in value:
            if set(value) - {'$param', '$step', 'path'} or ('$param' in value) == ('$step' in value):
                raise ValueError('Invalid reference; use one of $param or $step')
            result = (parameters if '$param' in value else steps)[value.get('$param', value.get('$step'))]
            for key in value.get('path', []): result = result[key]
            return deepcopy(result)
        return {k: resolve(v, parameters, steps) for k, v in value.items()}
    if isinstance(value, list): return [resolve(v, parameters, steps) for v in value]
    return value


def patch_functions(previous, proposal, schema, material):
    s = api()
    patch = s.FunctionPatch.model_validate(proposal).model_dump()
    functions = {f['id']: f for f in previous if f['id'] not in patch['remove_ids']}
    if not set(patch['remove_ids']) <= {f['id'] for f in previous}:
        raise ValueError('Cannot remove unknown function')
    if len({f['id'] for f in patch['upsert']}) != len(patch['upsert']):
        raise ValueError('Duplicate function upsert')
    functions.update({f['id']: f for f in patch['upsert']})
    elements = {x['id'] for values in schema.values() for x in values}
    for function in functions.values():
        s.check_evidence(function['evidence'], material)
        if not set(function['schema_dependencies']) <= elements:
            raise ValueError('Stale function schema dependency')
        params = [p['name'] for p in function['parameters']]
        if len(params) != len(set(params)): raise ValueError('Duplicate function parameter')
        for p in function['parameters']:
            if any(p.get(k) and p[k] not in elements for k in ('class_id', 'property_id')):
                raise ValueError('Unknown function parameter schema type')
        seen = set()
        def refs(value):
            if isinstance(value, dict):
                if '$step' in value and value['$step'] not in seen: raise ValueError('Forward/unknown step reference')
                if '$param' in value and value['$param'] not in params: raise ValueError('Unknown parameter reference')
                for child in value.values(): refs(child)
            elif isinstance(value, list):
                for child in value: refs(child)
        for step in function['steps']:
            if step['id'] in seen or step['id'] in params: raise ValueError('Duplicate/shadowed function step')
            if step['parameter'] and step['parameter'] not in params: raise ValueError('Unknown parameter')
            refs(step['arguments'])
            seen.add(step['id'])
        if function['output_step'] not in seen: raise ValueError('Unknown output step')
    return list(functions.values()), patch['tests']


def function_diff(before, after):
    a, b = ({f['id']: f for f in values} for values in (before, after))
    return {'added': sorted(b.keys()-a.keys()), 'removed': sorted(a.keys()-b.keys()),
            'modified': sorted(k for k in a.keys() & b.keys() if a[k] != b[k])}


def run_function(function, arguments, schema, graph, observed=None):
    s = api()
    specs = {p['name']: p for p in function['parameters']}
    if set(arguments) != set(specs): raise ValueError('Arguments must exactly match function signature')
    facts = {f['id']: f for f in graph['data_facts']}
    entities = {e['id']: e for e in graph['entities']}
    elements = {x['id']: x for values in schema.values() for x in values}
    numeric_proofs = {}
    for name, spec in specs.items():
        value = arguments[name]
        kind = spec['kind']
        if kind == 'fact':
            if value not in facts or (observed is not None and value not in observed): raise ValueError('Unknown/unobserved fact')
            fact = facts[value]
            if spec['property_id'] and fact['predicate'] != spec['property_id']: raise ValueError('Wrong fact predicate')
            if spec['class_id'] and not s.subclass(entities[fact['subject']]['class_id'], spec['class_id'], schema):
                raise ValueError('Wrong fact subject class')
        elif kind == 'schema_element':
            if value not in elements: raise ValueError('Unknown schema argument')
        elif kind == 'entity':
            if value not in entities: raise ValueError('Unknown entity argument')
        elif kind == 'entity_ids':
            if not isinstance(value, list) or not set(value) <= entities.keys(): raise ValueError('Unknown entity list')
        elif kind == 'number':
            d=Decimal(str(value))
            if not d.is_finite():raise ValueError('Finite numeric selector required')
            # Years and other numeric selectors are legitimate lookup/filter
            # parameters. Only arithmetic operands require source grounding.
            arithmetic_use=any(st['operator']=='calculate' and re.search(r'\b'+re.escape(name)+r'\b',st.get('expression') or '')
                               for st in function['steps'])
            if arithmetic_use and d not in {Decimal(x) for x in (0,1,100,1000,1000000,1000000000)}:
                matches=[]
                for fid,fact in facts.items():
                    if spec['property_id'] and fact['predicate']!=spec['property_id']:continue
                    if spec['class_id'] and not s.subclass(entities[fact['subject']]['class_id'],spec['class_id'],schema):continue
                    try:
                        if Decimal(numeric_value(fact))==d:matches.append(fid)
                    except (ValueError,InvalidOperation):pass
                if not matches:raise ValueError('Arithmetic numeric argument must match an evidenced BASE-unit fact')
                numeric_proofs[name]=set(matches)
        elif not isinstance(value, str): raise ValueError('String argument expected')
    values, proofs, trace, operands = {}, dict(numeric_proofs), [], dict(numeric_proofs)
    for step in function['steps']:
        op, sid = step['operator'], step['id']
        args = resolve(step.get('arguments', {}), arguments, values)
        support = set()
        operand_ids = set()
        if op == 'lookup_fact':
            fid = arguments[step['parameter']]
            f = facts[fid]
            value = numeric_value(f) if next(p for p in schema['data_properties'] if p['id'] == f['predicate'])['datatype'] in ('integer','decimal') else f['value']
            support = {fid}
            operand_ids = {fid}
        elif op == 'lookup_schema':
            eid = arguments[step['parameter']]
            value, support = elements[eid]['description'], {'schema:'+eid}
        elif op == 'calculate':
            env = {k: v for k, v in values.items() if isinstance(v, (str,int,float))}
            env.update({k: str(arguments[k]) for k,p in specs.items() if p['kind']=='number'})
            value, used = s.calculate(step['expression'] or '', env)
            support = set().union(*(proofs.get(k, set()) for k in used))
            operand_ids = set().union(*(operands.get(k,set()) for k in used))
            compatible_arithmetic(step['expression'] or '', operand_ids, graph, schema)
        elif op == 'select_value':
            items = args['items']
            if isinstance(items, dict) and 'value' in items:
                value = items['value']
            else:
                rows = items.get('entities', items) if isinstance(items, dict) else items
                if not isinstance(rows, list) or len(rows) != 1:
                    raise ValueError('select_value needs exactly one row; filter first, never arbitrarily take first')
                row = rows[0]
                value = row.get('properties', row)[args['field']]
                if isinstance(value, list): raise ValueError('Multiple property values; refine the schema/graph identity')
                operand_ids = {f['id'] for f in graph['data_facts'] if f['subject']==row.get('id') and f['predicate']==args['field']}
            if isinstance(items,dict) and 'value' in items:
                # Unwrapping an aggregate inherits the aggregate's actual operands.
                ref=step.get('arguments',{}).get('items',{})
                if isinstance(ref,dict) and '$step' in ref:operand_ids.update(operands.get(ref['$step'],set()))
        elif op == 'select_ids':
            items = args['items']
            value = [r['id'] for r in (items['entities'] if isinstance(items, dict) else items)]
        else:
            value, support = dispatch(op, args, schema, graph)
            if op=='aggregate_values' and args['request'].get('field'):
                rows=args['items'].get('entities',[]) if isinstance(args['items'],dict) else args['items']
                row_ids={r['id'] for r in rows if isinstance(r,dict) and 'id' in r}
                operand_ids={f['id'] for f in graph['data_facts'] if f['subject'] in row_ids and f['predicate']==args['request']['field']}
                compatible_arithmetic('aggregate+',operand_ids,graph,schema)
        # Carry referenced input provenance even when an aggregation returns a scalar.
        def referenced(v):
            if isinstance(v, dict):
                if '$step' in v: support.update(proofs[v['$step']])
                for child in v.values(): referenced(child)
            elif isinstance(v, list):
                for child in v: referenced(child)
        referenced(step.get('arguments', {}))
        values[sid], proofs[sid] = value, support
        operands[sid]=operand_ids
        trace.append({'step_id': sid, 'operator': op, 'value': value, 'fact_ids': sorted(support)})
    sid = function['output_step']
    value = values[sid]
    if function['output_kind'] == 'numeric':
        if isinstance(value, bool) or not Decimal(str(value)).is_finite(): raise ValueError('Numeric output must be finite scalar')
        value = str(value)
    elif function['output_kind'] == 'text' and not isinstance(value,str): raise ValueError('Text output must be a string')
    elif function['output_kind'] == 'list' and not isinstance(value,list): raise ValueError('List output must be a list')
    if not proofs[sid]: raise ValueError('Output has no source-fact dependency')
    return {'value': value, 'kind': function['output_kind'], 'fact_ids': sorted(proofs[sid]),
            'function_id': function['id'], 'answer_ready': function.get('answer_ready',True), 'trace': trace}


def test_functions(library, tests, schema, graph):
    index = {f['id']: f for f in library}
    results = []
    for test in tests:
        try:
            result = run_function(index[test['function_id']], test['arguments'], schema, graph)
            results.append({**test, 'status': 'passed', 'result': result})
        except (ValueError, KeyError, TypeError, InvalidOperation, ZeroDivisionError, SyntaxError, IndexError) as exc:
            results.append({**test, 'status': 'failed', 'error': str(exc)[:600]})
    passed = {r['function_id'] for r in results if r['status']=='passed'}
    failed = {r['function_id'] for r in results if r['status']=='failed'}
    return results, [f for f in library if f['id'] in passed-failed]


def compatible_arithmetic(expression, ids, graph, schema=None):
    facts = {f['id']: f for f in graph['data_facts']}
    units = [facts[k].get('unit') for k in ids if k in facts]
    currencies = {u['unit'].casefold() for u in units if u and u['kind']=='currency'}
    if len(currencies)>1: raise ValueError('Mixed or unresolved currencies cannot be combined')
    if ('+' in expression or '-' in expression) and len({u['kind'] for u in units if u})>1:
        raise ValueError('Addition/subtraction needs compatible quantity kinds')
    if schema is None:return
    props={p['id']:p for p in schema['data_properties']}
    def path_values(subject,path):
        frontier={subject}
        for i,predicate in enumerate(path):
            following={f['object'] for f in graph['object_facts'] if f['subject'] in frontier and f['predicate']==predicate}
            literals={f['value'] for f in graph['data_facts'] if f['subject'] in frontier and f['predicate']==predicate}
            if i==len(path)-1:return following|literals
            frontier=following
        return set()
    selected=[facts[k] for k in ids if k in facts and props.get(facts[k]['predicate'],{}).get('period_path')]
    for i,left in enumerate(selected):
        p=props[left['predicate']]
        for right in selected[i+1:]:
            if right['predicate']!=left['predicate']:continue
            lp=path_values(left['subject'],p['period_path']);rp=path_values(right['subject'],p['period_path'])
            if len(lp)!=1 or len(rp)!=1:raise ValueError('Schema period binding is missing/ambiguous; repair observation identity')
            if lp==rp:continue
            for path in p.get('comparison_keys',[]):
                a=path_values(left['subject'],path);b=path_values(right['subject'],path)
                if len(a)!=1 or len(b)!=1 or a!=b:
                    raise ValueError('Schema cross-period comparison key differs or is unverified: '+ '/'.join(path))


def run_agent(client, prompt, question, schema, graph, cache, max_turns=20, functions=None):
    s = api()
    facts = {f['id']: f for k in ('object_facts','data_facts') for f in graph[k]}
    props = {p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
    ents = {e['id']:e for e in graph['entities']}
    schema_proofs = {'schema:'+x['id']:x['evidence'] for xs in schema.values() for x in xs}
    schema_proofs.update({'entity:'+e['id']:e['evidence'] for e in graph['entities']})
    observed, results, events = set(), {}, []
    attempts = {}
    consecutive_errors = 0
    for turn in range(max_turns):
        packet = {'question':question,'schema':schema,'entity_catalog':graph['entities'],
                  'observed_facts':[facts[k] for k in sorted(observed) if k in facts],
                  'recent_steps':events[-6:],'results':results,'graph_issues':graph['issues'],
                  'available_functions':functions or [],'answer_contract':answer_contract(),
                  'operator_catalog':operator_manifest()['public_graph_operators'],
                  'remaining_turns':max_turns-turn}
        response,key = s.invoke(client,prompt,packet,s.Action,lambda v:v,cache)
        a = s.Action.model_validate(response)
        event = {'turn':turn+1,'action':response,'request_key':key}
        events.append(event)
        fingerprint = s.digest({k:v for k,v in response.items() if k!='reason'})
        attempts[fingerprint] = attempts.get(fingerprint,0)+1
        try:
            if attempts[fingerprint]>1 and a.action!='abstain':
                if attempts[fingerprint]>=3:
                    return {'events':events,'answer':None,'abstained':True,'reason':'repeated_action_no_progress','support':[]}
                raise ValueError('Repeated unchanged action. Change filters/arguments/operator or abstain; a third identical call stops.')
            if a.action=='query_graph':
                if a.class_id and a.class_id not in {c['id'] for c in schema['classes']}: raise ValueError('Unknown class')
                if a.property_id and a.property_id not in props: raise ValueError('Unknown property')
                if a.subject_id and a.subject_id not in ents: raise ValueError('Unknown entity')
                selected = [f for f in facts.values()
                    if (not a.subject_id or f['subject']==a.subject_id)
                    and (not a.property_id or f['predicate']==a.property_id)
                    and (not a.class_id or s.subclass(ents[f['subject']]['class_id'],a.class_id,schema))
                    and (not a.text or a.text.casefold() in json.dumps([f,ents[f['subject']]],ensure_ascii=False).casefold())]
                rows = []
                for f in selected[:100]:
                    row = {**f,'subject_label':ents[f['subject']]['label']}
                    if 'value' in f and props[f['predicate']]['datatype'] in ('integer','decimal'):
                        try: row['base_value']=numeric_value(f)
                        except ValueError: row['base_value']=None
                    rows.append(row)
                observed.update(f['id'] for f in rows)
                event['observation']={'facts':rows,'total_matches':len(selected),
                    'advice':'No match: try entity lookup and incoming traversal; do not repeat unchanged.' if not rows else None}
            elif a.action=='oak_operator':
                # Operator inputs may reference earlier result values via $step.
                args=resolve(a.arguments,{}, {rid:r['value'] for rid,r in results.items()})
                value,support=dispatch(a.operator,args,schema,graph)
                observed.update(support)
                rid='result'+str(turn+1)
                results[rid]={'value':value,'fact_ids':sorted(support),'answer_ready':False}
                event['observation']={'result_id':rid,**results[rid]}
            elif a.action=='extract_runtime_slots':
                class Backend:
                    def ask(self,system,value,stage):
                        text,_,stop=client.complete(system,value)
                        if stop!='stop':raise ValueError('Incomplete slots')
                        return json.loads(text.strip().removeprefix('```json').removesuffix('```'))
                value=oak().extract_runtime_slots(query=question,slot_specs=a.arguments['slot_specs'],backend=Backend(),max_attempts=2)
                event['observation']=value
            elif a.action=='call_function':
                index={f['id']:f for f in functions or []}
                if a.function_id not in index: raise ValueError('Unavailable function')
                result=run_function(index[a.function_id],a.arguments,schema,graph,observed)
                observed.update(result['fact_ids'])
                rid='result'+str(turn+1);results[rid]=result
                event['observation']={'result_id':rid,**result}
            elif a.action=='calculate':
                chosen=set(a.fact_ids)
                if not chosen or not chosen<=observed: raise ValueError('Supply observed numeric fact IDs')
                env={k:numeric_value(facts[k]) for k in chosen}
                # Explicit aliases are allowed; never guess f1/f2 by ordering.
                for alias,fid in a.bindings.items():
                    if not alias.isidentifier() or alias in env or fid not in chosen:raise ValueError('Invalid explicit alias binding')
                    env[alias]=env[fid]
                compatible_arithmetic(a.expression or '',chosen,graph,schema)
                try:value,used=s.calculate(a.expression or '',env)
                except ValueError as exc:raise ValueError(str(exc)+'; available variables: '+','.join(sorted(env))) from None
                used={a.bindings.get(k,k) for k in used}
                rid='result'+str(turn+1)
                results[rid]={'value':value,'fact_ids':sorted(used),'kind':'numeric','answer_ready':True}
                event['observation']={'result_id':rid,**results[rid]}
            elif a.action=='abstain':
                return {'events':events,'answer':None,'abstained':True,'reason':a.reason,'support':[]}
            else:
                if not a.answer:raise ValueError('Missing answer')
                support=set(a.support)
                if a.result_id:
                    result=results[a.result_id]
                    if not result.get('answer_ready'):raise ValueError('This result is retrieval-only; calculate or call a scalar function')
                    support.update(result['fact_ids'])
                    if a.answer.kind=='numeric':
                        if Decimal(str(a.answer.value))!=Decimal(str(result['value'])):raise ValueError('Answer must match result base value')
                    elif a.answer.value!=result['value']:raise ValueError('Answer must match selected result')
                elif a.answer.kind=='numeric':
                    if not any(k in facts and 'value' in facts[k] and props[facts[k]['predicate']]['datatype'] in ('integer','decimal')
                               and Decimal(str(a.answer.value))==Decimal(numeric_value(facts[k])) for k in support):
                        raise ValueError('Numeric finish needs matching BASE value or result_id')
                if not support or not support<=observed:raise ValueError('Finish requires observed source facts')
                evidence=[e for k in sorted(support) for e in (schema_proofs[k] if k in schema_proofs else facts[k]['evidence'])]
                return {'events':events,'answer':a.answer.model_dump(),'abstained':False,'support':sorted(support),'evidence':evidence}
            consecutive_errors = 0
        except (ValueError,KeyError,TypeError,IndexError,InvalidOperation,ZeroDivisionError,SyntaxError) as exc:
            event['observation']={'error':str(exc)[:1200]}
            consecutive_errors += 1
            if consecutive_errors >= 4:
                return {'events':events,'answer':None,'abstained':True,'reason':'consecutive_execution_errors','support':[]}
    return {'events':events,'answer':None,'abstained':False,'reason':'turn_budget_exhausted','support':[]}
