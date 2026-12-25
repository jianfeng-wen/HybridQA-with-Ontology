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
    from . import sequential_schema_v4 as s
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
                    Decimal('.01'): r'%|per[\s-]*cent|\bcents?\b|\bpence\b'}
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
    return format(value,'f')


def graph_adapter(schema, graph):
    """Preserve each fact identity; multiple values never overwrite one another."""
    props = {p['id']: p for p in schema['data_properties']}
    nodes = {e['id']: {'id': e['id'], 'type': e['class_id'],
             'primary_key': {}, 'properties': {}, '_support_ids': ['entity:'+e['id']]} for e in graph['entities']}
    for f in graph['data_facts']:
        value = f['value']
        if props[f['predicate']]['datatype'] in ('integer', 'decimal'):
            try:
                value = float(numeric_value(f))
            except ValueError:
                value = None  # Cannot accidentally aggregate a reported amount of unknown scale.
                nodes[f['subject']].setdefault('_unverified_properties',[]).append(f['predicate'])
                nodes[f['subject']].setdefault('_quantity_issues',[]).append({
                    'predicate':f['predicate'],'fact_id':f['id'],
                    'reported_value':f['value'],'unit':deepcopy(f.get('unit'))})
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
    adapted={'entities': list(nodes.values()), 'relations': edges}
    from .graph_bindings_v4 import assign_primary_keys
    assign_primary_keys(schema,graph,adapted)
    return adapted


def _name_like_property(schema, field):
    prop=next((p for p in schema.get('data_properties',[]) if p['id']==field),None)
    if not prop or prop.get('datatype') not in ('string','date','dateTime'):return False
    text=' '.join([prop.get('id',''),prop.get('label',''),prop.get('semantic_role',''),
                   prop.get('description','')]).casefold()
    return prop.get('datatype')=='string' and any(word in text for word in ('name','label','title'))


def _normalized_surface(raw,label,evidence=(),field=None,class_id=None):
    from .matching_policy_v6 import canonical_text
    from .surface_normalization_v6 import markers_for
    if not isinstance(raw,str):return raw,None
    raw_tokens=canonical_text(raw).split()
    if not raw_tokens:return raw,None
    markers=markers_for(field,class_id)
    def candidate(label_or_quote):
        tokens=canonical_text(label_or_quote).split()
        positions=[i for i in range(len(tokens)-len(raw_tokens)+1)
                   if tokens[i:i+len(raw_tokens)]==raw_tokens]
        if len(positions)!=1:return None
        index=positions[0];extra=tokens[:index]+tokens[index+len(raw_tokens):]
        return (label_or_quote.strip(),extra) if extra and set(extra)<=markers else None
    if isinstance(label,str) and canonical_text(raw)!=canonical_text(label):
        matched=candidate(label)
        if matched:
            return matched[0],{'code':'name_surface_normalized','original':raw,
                'effective':matched[0],'added_tokens':matched[1],'basis':'entity.label'}
    if re.fullmatch(r'[A-Za-z0-9 .&\'()\-]+',raw.strip()):
        marker=r'(?:(?:FC|CF|AFC|SC|AC|Club|Football|Association)\s+)?'
        pattern=re.compile(r'(?i)\b('+marker+re.escape(raw.strip())+r')\b')
        found=[]
        for row in evidence or []:
            quote=row.get('quote','')
            for match in pattern.finditer(quote):
                text=match.group(1).strip()
                matched=candidate(text)
                if matched:
                    found.append((matched[0],matched[1],row,quote))
        unique={(row[0],row[2].get('source_id'),row[3]) for row in found}
        if len({row[0] for row in found})==1 and len(unique)==1:
            effective,extra,row,quote=found[0]
            return effective,{'code':'name_surface_normalized','original':raw,
                'effective':effective,'added_tokens':extra,'basis':'function.evidence',
                'source_id':row.get('source_id'),'quote':quote}
    return raw,None


def _quantity_issue(rows, field):
    for row in rows:
        if not isinstance(row,dict):continue
        for issue in row.get('_quantity_issues',[]):
            if issue['predicate']==field:
                raise ValueError('UNVERIFIED_NUMERIC_PROPERTY: '+field+' fact='+issue['fact_id']+
                    ' reported_value='+str(issue['reported_value'])+' unit='+
                    str((issue.get('unit') or {}).get('unit','missing')))


def dispatch(operator, arguments, schema, graph, prepared=False, adapted=None):
    if not prepared:
        from .graph_policy_v6 import enrich
        graph=enrich(schema,graph)
    if operator not in PUBLIC:
        raise ValueError('Unknown OAK operator: '+str(operator))
    args = deepcopy(arguments)
    if operator in ('filter_numeric','aggregate_values'):
        rows=args.get('entities',args.get('items',[]))
        if isinstance(rows,dict):rows=rows.get('entities',rows.get('value',[]))
        selected={r['id'] for r in rows if isinstance(r,dict) and 'id' in r} if isinstance(rows,list) else set()
        fields=[c['field'] for c in args.get('conditions',[])] if operator=='filter_numeric' else [args.get('request',{}).get('field')]
        for field in fields:
            kinds={f['unit']['unit'] for f in graph['data_facts'] if f['subject'] in selected and f['predicate']==field and (f.get('unit') or {}).get('kind')=='physical'}
            if len(kinds)>1:raise ValueError('Physical units differ for '+str(field)+'; conversion required')
    if adapted is None:adapted = graph_adapter(schema, graph)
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
    from .operator_contracts import call
    from .matching_policy_v6 import prepare_matching
    args.pop('graph',None)
    args = prepare_matching(operator, args, adapted, schema)
    result = call(operator,args,adapted)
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
    from .function_models_v4 import template_types
    patch = s.FunctionPatch.model_validate(proposal).model_dump()
    functions = {f['id']: f for f in previous if f['id'] not in patch['remove_ids']}
    if not set(patch['remove_ids']) <= {f['id'] for f in previous}:
        raise ValueError('Cannot remove unknown function')
    if len({f['id'] for f in patch['upsert']}) != len(patch['upsert']):
        raise ValueError('Duplicate function upsert')
    functions.update({f['id']: f for f in patch['upsert']})
    elements = {x['id'] for values in schema.values() for x in values}
    for function in functions.values():
        template_types(function,schema)
        for param in function['parameters']:
            resolver=param.get('resolver')
            if resolver and (resolver['class_id'] not in {c['id'] for c in schema['classes']} or (resolver['property_id'] and resolver['property_id'] not in {p['id'] for p in schema['data_properties']})):
                raise ValueError('Resolver references unknown schema class/property')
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


class FunctionExecutionError(ValueError):
    partial_trace=[]


def typed_projection_inputs(args, op, schema, adaptations):
    """Restrict entity rows by declared domain, never by result value."""
    key = 'entities' if op == 'project_properties' else 'items'
    fields = args.get('property_names') if key == 'entities' else [args.get('field')]
    domains = {p['domain'] for p in schema.get('data_properties', []) if p['id'] in fields}
    rows = args[key]
    if isinstance(rows, dict):
        rows = rows.get('entities')
    if not domains or not isinstance(rows, list):
        return
    kept = [r for r in rows if not isinstance(r, dict) or not r.get('type')
            or any(api().subclass(r['type'], domain, schema) for domain in domains)]
    if len(kept) != len(rows):
        adaptations.append(dict(code='projection_domain_filter', domains=sorted(domains),
                                before=len(rows), after=len(kept)))
        args[key] = kept


RECORD_METADATA = ('id', 'type', 'primary_key', '_primary_key', '_primary_key_owner',
                   '_support_ids', '_quantity_issues', '_unverified_properties')


def record_view(value, entities):
    """Expose every row as an entity record carrying id, type and properties.

    A projection keeps its fields at row level, so wrapping them into properties
    preserves row identity, provenance and row alignment. Columns are never
    flattened or reordered into a shared answer list.
    """
    if isinstance(value, dict) and 'entities' in value:
        value = value['entities']
    if not isinstance(value, list):
        raise ValueError('Records output must be an entity collection')
    records = []
    for row in value:
        if not isinstance(row, dict) or not {'id', 'type'} <= row.keys():
            raise ValueError('Records output requires id, type and properties')
        if 'properties' in row:
            record = row
            if not isinstance(record['properties'], dict):
                raise ValueError('Records output requires id, type and properties')
        else:
            record = {'id': row['id'], 'type': row['type'],
                      'primary_key': deepcopy(row.get('primary_key', {})),
                      '_support_ids': list(row.get('_support_ids') or ['entity:' + str(row['id'])]),
                      'properties': {k: v for k, v in row.items() if k not in RECORD_METADATA}}
            for key in ('_quantity_issues', '_unverified_properties'):
                if key in row:
                    record[key] = deepcopy(row[key])
        if record['id'] not in entities:
            raise ValueError('Records output contains an unknown entity ID')
        if entities[record['id']]['class_id'] != record['type']:
            raise ValueError('Records output type disagrees with current graph identity')
        records.append(record)
    return records


def run_function(function, arguments, schema, graph, observed=None, prepared=False):
    if not prepared:
        from .graph_policy_v6 import enrich
        graph=enrich(schema,graph)
    prepared_adapter=graph_adapter(schema,graph) if prepared else None
    s = api()
    specs = {p['name']: p for p in function['parameters']}
    arguments=deepcopy(arguments)
    if set(arguments)-specs.keys():raise ValueError('Unknown function arguments: '+repr(sorted(set(arguments)-specs.keys())))
    for name,p in specs.items():
        if name not in arguments:
            if p.get('required',True):raise ValueError('Missing required function argument: '+name)
            arguments[name]=p.get('default')
    facts = {f['id']: f for f in graph['data_facts']}
    entities = {e['id']: e for e in graph['entities']}
    elements = {x['id']: x for values in schema.values() for x in values}
    numeric_proofs = {}
    parameter_proofs = {}
    for name, spec in specs.items():
        value = arguments[name]
        kind = spec['kind']
        if value is None and spec.get('nullable'):continue
        if kind=='boolean':
            if type(value) is not bool:raise ValueError('Boolean argument required')
            continue
        if kind == 'fact':
            if value not in facts or (observed is not None and value not in observed): raise ValueError('Unknown/unobserved fact')
            fact = facts[value]
            if spec['property_id'] and fact['predicate'] != spec['property_id']: raise ValueError('Wrong fact predicate')
            if spec['class_id'] and not s.subclass(entities[fact['subject']]['class_id'], spec['class_id'], schema):
                raise ValueError('Wrong fact subject class')
        elif kind == 'schema_element':
            from .schema_arguments_v6 import validate_value
            validate_value(spec, value, schema, source='runtime')
        elif kind == 'entity':
            if value not in entities: raise ValueError('Unknown entity argument')
        elif kind == 'entity_ids':
            if not isinstance(value, list) or not set(value) <= entities.keys(): raise ValueError('Unknown entity list')
        elif kind == 'entity_records':
            if not isinstance(value,list):raise ValueError('entity_records argument must be a list of entity records')
            target=spec.get('class_id')
            support=set()
            for record in value:
                if not isinstance(record,dict) or not {'id','type','properties'}<=record.keys():
                    raise ValueError('entity_records requires id, type and properties for every record')
                eid=record['id']
                if eid not in entities:raise ValueError('Unknown entity record ID '+str(eid))
                actual=entities[eid]
                if record['type']!=actual['class_id']:raise ValueError('Entity record type disagrees with current graph')
                if target and not s.subclass(actual['class_id'],target,schema):
                    raise ValueError('Entity record has incompatible Schema type')
                if not isinstance(record['properties'],dict):raise ValueError('Entity record properties must be a mapping')
                support.update(record.get('_support_ids') or {'entity:'+eid})
            parameter_proofs[name]=support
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
    from .temporal_function_contract_v6 import check_step, validate_conditions
    temporal_plans = validate_conditions(function, schema)
    temporal_state, temporal_checks = {}, []
    values, proofs, trace, operands = {}, dict(numeric_proofs), [], dict(numeric_proofs)
    output_adaptations=[]
    for step in function['steps']:
        adaptation_start=len(output_adaptations)
        try:
            op, sid = step['operator'], step['id']
            args = resolve(step.get('arguments', {}), arguments, values)
            if function.get('typed_projection') and op in ('project_properties','column_values','select_value'):
                typed_projection_inputs(args, op, schema, output_adaptations)
            support = set()
            operand_ids = set()
            if op == 'query_bindings':
                from .query_bindings_v6 import run_query
                rows=run_query(schema,graph,args)
                value=[r['value'] for r in rows]
                support={fid for r in rows for fid in r['fact_ids']}
                operand_ids=support & facts.keys()
            elif op == 'lookup_fact':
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
                compatible_arithmetic(step['expression'] or '', operand_ids, graph, schema if function.get('semantic_task') in ('difference','ratio','average','comparison') else None)
            elif op == 'select_value':
                items = args['items']
                if isinstance(items, dict) and 'value' in items:
                    value = items['value']
                else:
                    rows = items.get('entities', items) if isinstance(items, dict) else items
                    if args.get('ignore_missing'):
                        field=args.get('field')
                        rows=[r for r in rows if (r.get('properties',r).get(field) if isinstance(r,dict) else r) is not None]
                    if not isinstance(rows, list) or len(rows) != 1:
                        raise ValueError('CARDINALITY: select_value expected1 row, found '+str(len(rows) if isinstance(rows,list) else type(rows).__name__)+ '; refine lookup/period/metric filters')
                    row = rows[0]
                    if isinstance(row,dict):
                        properties=row.get('properties',row);field=args['field']
                        _quantity_issue([row],field)
                        value=properties.get(field)
                        entity_label=properties.get('name') or entities.get(row.get('id'),{}).get('label')
                        if value is None and _name_like_property(schema,field) and entity_label:
                            value=entity_label
                            output_adaptations.append({'code':'entity_label_fallback','field':field,
                                'entity_id':row.get('id'),'effective':value,'basis':'entity.label'})
                        if _name_like_property(schema,field):
                            value,normalization=_normalized_surface(value,entity_label,function.get('evidence'),
                                field,row.get('type'))
                            if normalization:
                                normalization['entity_id']=row.get('id')
                                output_adaptations.append(normalization)
                    elif 'field' not in args:value=row
                    else:raise ValueError('Scalar list has no named field')
                    if isinstance(value, list): raise ValueError('Multiple property values; refine the schema/graph identity')
                    operand_ids = {f['id'] for f in graph['data_facts'] if isinstance(row,dict) and f['subject']==row.get('id') and f['predicate']==args.get('field')}
                if isinstance(items,dict) and 'value' in items:
                    # Unwrapping an aggregate inherits the aggregate's actual operands.
                    ref=step.get('arguments',{}).get('items',{})
                    if isinstance(ref,dict) and '$step' in ref:operand_ids.update(operands.get(ref['$step'],set()))
            elif op == 'column_values':
                items=args['items']; items=items.get('entities',items.get('value',items)) if isinstance(items,dict) else items
                if not isinstance(items,list):raise ValueError('column_values requires rows')
                field=args['field'];value=[]
                _quantity_issue(items,field)
                for row in items:
                    properties=row.get('properties',row)
                    item=properties.get(field)
                    entity_label=properties.get('name') or entities.get(row.get('id'),{}).get('label')
                    if item is None and _name_like_property(schema,field) and entity_label:
                        item=entity_label
                        output_adaptations.append({'code':'entity_label_fallback','field':field,
                            'entity_id':row.get('id'),'effective':item,'basis':'entity.label'})
                    if _name_like_property(schema,field):
                        item,normalization=_normalized_surface(item,entity_label,function.get('evidence'),
                            field,row.get('type'))
                        if normalization:
                            normalization['entity_id']=row.get('id')
                            output_adaptations.append(normalization)
                    value.append(item)
            elif op == 'format_values':
                items=args['items']; seq=items if isinstance(items,list) else [items]
                style=args['style']; decimals=args.get('decimals')
                if style not in ('number','text','percent'):raise ValueError('Unsupported formatting style')
                value=[]
                for v in seq:
                    if style=='text':render=str(v)
                    else:
                        d=Decimal(str(v))*(100 if style=='percent' else 1)
                        render=format(d,('.'+str(decimals)+'f') if decimals is not None else 'f')
                        if style=='percent':render+='%'
                    value.append(render)
                if not isinstance(items,list):value=value[0]
            elif op == 'text_span':
                value=args['text']
                if not isinstance(value,str):raise ValueError('text_span needs source text')
                for key in ('start_after','end_before'):
                    marker=args.get(key)
                    if marker:
                        if marker not in value and args.get('if_missing')=='unchanged':continue
                        if value.count(marker)!=1:raise ValueError('Text span marker must occur exactly once')
                        value=value.split(marker,1)[1 if key=='start_after' else 0]
                value=value.strip()
            elif op == 'select_ids':
                items = args['items']
                value = [r['id'] for r in (items['entities'] if isinstance(items, dict) else items)]
            elif op in ('union_ids','intersect_ids'):
                collections=args['collections']
                if not isinstance(collections,list) or any(not isinstance(v,list) for v in collections):
                    raise ValueError(op+' requires a list of ID lists')
                if any(not isinstance(eid,str) or eid not in entities for seq in collections for eid in seq):
                    raise ValueError(op+' requires actual graph entity IDs')
                if op=='union_ids':
                    value=list(dict.fromkeys(eid for seq in collections for eid in seq))
                else:
                    value=list(dict.fromkeys(eid for eid in (collections[0] if collections else [])
                                             if all(eid in seq for seq in collections[1:])))
            else:
                value, support = dispatch(op, args, schema, graph,
                    prepared=prepared, adapted=prepared_adapter)
                if op=='project_properties' and isinstance(value,list):
                    fields=args.get('property_names',[])
                    for row in value:
                        properties=row.get('properties',row)
                        for field in fields:
                            _quantity_issue([row],field)
                            item=properties.get(field)
                            entity_label=properties.get('name') or entities.get(row.get('id'),{}).get('label')
                            if item is None and _name_like_property(schema,field) and entity_label:
                                properties[field]=entity_label
                                output_adaptations.append({'code':'entity_label_fallback','field':field,
                                    'entity_id':row.get('id'),'effective':properties[field],
                                    'basis':'entity.label'})
                            elif _name_like_property(schema,field):
                                normalized,normalization=_normalized_surface(item,entity_label,function.get('evidence'),
                                    field,row.get('type'))
                                if normalization:
                                    properties[field]=normalized;normalization['entity_id']=row.get('id')
                                    output_adaptations.append(normalization)
                if op=='aggregate_values' and args['request'].get('field'):
                    rows=args['items'].get('entities',[]) if isinstance(args['items'],dict) else args['items']
                    row_ids={r['id'] for r in rows if isinstance(r,dict) and 'id' in r}
                    operand_ids={f['id'] for f in graph['data_facts'] if f['subject'] in row_ids and f['predicate']==args['request']['field']}
                    compatible_arithmetic('aggregate+',operand_ids,graph,schema if function.get('semantic_task') in ('difference','ratio','average','comparison') else None)
            # Carry referenced input provenance even when an aggregation returns a scalar.
            entity_logic=op in ('lookup_entities','traverse_relations','project_properties',
                'filter_categorical','filter_numeric','filter_set_overlap','filter_relation_connected')
            def referenced(v):
                if isinstance(v, dict):
                    if '$step' in v: support.update(proofs[v['$step']])
                    if '$param' in v and not entity_logic:
                        support.update(parameter_proofs.get(v['$param'],set()))
                    for child in v.values(): referenced(child)
                elif isinstance(v, list):
                    for child in v: referenced(child)
            referenced(step.get('arguments', {}))
            values[sid], proofs[sid] = value, support
            operands[sid]=operand_ids
            step_temporal = check_step(temporal_plans, step, args, value, arguments, values,
                                       schema, graph, temporal_state) if temporal_plans else []
            temporal_checks.extend(step_temporal)
            step_trace={'step_id': sid, 'operator': op, 'value': value, 'fact_ids': sorted(support)}
            if step_temporal:
                step_trace['temporal_checks'] = step_temporal
            if len(output_adaptations)>adaptation_start:
                step_trace['output_adaptations']=deepcopy(output_adaptations[adaptation_start:])
            trace.append(step_trace)
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            trace.append({'step_id':step['id'],'operator':step['operator'],'error':str(exc)})
            error=FunctionExecutionError('FUNCTION_STEP '+step['id']+': '+str(exc))
            error.partial_trace=trace
            error.code='UNIT_UNKNOWN' if str(exc).startswith(('UNVERIFIED_NUMERIC_PROPERTY:','UNIT_UNKNOWN:')) else 'FUNCTION_STEP'
            raise error from exc
    sid = function['output_step']
    try:
        value = values[sid]
        if function['output_kind']=='records':
            value=record_view(value,entities)
            if function.get('answer_ready',True):raise ValueError('Records output cannot be an answer-ready function')
        elif function['output_kind'] == 'numeric':
            if isinstance(value, bool) or not Decimal(str(value)).is_finite(): raise ValueError('Numeric output must be finite scalar')
            value = str(value)
        elif function['output_kind'] == 'text' and not isinstance(value,str): raise ValueError('Text output must be a string')
        elif function['output_kind'] == 'list' and not isinstance(value,list): raise ValueError('List output must be a list')
        if function.get('answer_ready',True):
            if function['output_kind']=='text' and not value:raise ValueError('Answer-ready text is empty')
            if function['output_kind']=='list' and any(isinstance(v,(dict,list)) for v in value):
                raise ValueError('Answer-ready list must contain scalar answer values, not projected records')
            if function['output_kind']=='list' and any(v is None or (isinstance(v,str) and not v.strip()) for v in value):
                raise ValueError('MISSING_VALUE: Answer-ready values cannot be null/blank; repair graph coverage or refine the property')
        empty = value == []
        if not proofs[sid] and not empty: raise ValueError('Output has no source-fact dependency')
        if function.get('projection_note'):
            output_adaptations.append({'code':'projection_rows_kept',
                'fields':list(function['projection_note'].get('fields',[])),
                'note':'Several projected fields stay row-aligned intermediate records; '
                       'select one field in a later program to answer with a scalar list.'})
        return {'value': value, 'kind': function['output_kind'], 'fact_ids': sorted(proofs[sid]),
                **({'temporal_checks': temporal_checks} if temporal_plans else {}),
                'function_id': function['id'], 'answer_ready': function.get('answer_ready',True), 'trace': trace,
                'empty': empty, 'evidence_status': 'empty_observation' if empty else 'source_backed',
                'output_adaptations':output_adaptations}
    except (ValueError,TypeError,ArithmeticError) as exc:
        if str(exc).startswith('EMPTY_RESULT:'):code='EMPTY_RESULT'
        elif str(exc).startswith('UNVERIFIED_NUMERIC_PROPERTY:'):code='UNIT_UNKNOWN'
        else:code='OUTPUT_TYPE'
        error=FunctionExecutionError(str(exc) if code == 'EMPTY_RESULT' else 'OUTPUT_TYPE: '+str(exc))
        error.partial_trace=trace
        error.code=code
        raise error from exc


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
    physical={u['unit'].casefold() for u in units if u and u['kind']=='physical'}
    if len(physical)>1:raise ValueError('Physical units differ; an explicit supported conversion is required')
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



def run_agent(*args, **kwargs):
    from .frozen_function_agent import run_agent as impl
    return impl(*args, **kwargs)
