"""Compile a bounded projection of S and verify a single row-local SPIRES candidate."""
import re

from .domain_graph_v6 import validate_shapes
from .graph_bindings_v4 import binding_issues
from .graph_identity_v6 import canonicalize_fact_ids, normalize_graph_ids
from .graph_policy_v6 import enrich
from .physical_units_v6 import check_graph
from .sequential_schema_v4 import digest, source_material


def compile_function(schema, fn):
    """Infer a directed root from declared schema dependencies. Do not guess a join direction."""
    props = {p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
    dependencies = set(fn['schema_dependencies'])
    if dependencies-{x['id'] for group in schema.values() for x in group}:
        raise ValueError('Unknown function dependency')
    fields = dependencies & props.keys()
    roots = {props[p]['domain'] for p in fields}-{props[p].get('range') for p in fields}
    if len(roots)!=1:
        raise ValueError('Need a unique directed root')
    return compile_projection(schema,roots.pop(),fields)


def compile_projection(schema, root, fields, *, max_depth=3, max_calls=12):
    """Expand direct owner slots, single-hop key components and mandatory roles.

    Each job binds one record, with one filler per selected predicate. Reject unsupported
    projections instead of truncating a required path or expanding cycles indefinitely.
    """
    classes = {c['id']:c for c in schema['classes']}
    props = {p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
    requested = set(fields)
    if not requested or not requested<=props.keys():
        raise ValueError('Unknown or empty requested field set')
    types, slots, mapping, owners = {},{},{},set()
    def visit(cid, stack):
        if cid in stack or len(stack)>max_depth or cid in owners or cid not in classes:
            raise ValueError('Cycle, repeated class, unknown type or excessive depth')
        owners.add(cid)
        if len(owners)>max_calls or not re.fullmatch(r'[A-Z][A-Za-z0-9_]*',cid):
            raise ValueError('Unsafe class name or projection too large')
        keys = classes[cid].get('primary_key') or []
        if not keys or any(len(k)!=1 for k in keys):
            raise ValueError('Need explicit single-hop key components')
        chosen = {k[0] for k in keys} | {k for k in requested if props[k]['domain']==cid}
        for rule in schema.get('constraints',[]):
            if rule['class_id']!=cid:
                continue
            if rule['kind'] in ('min_cardinality','exact_cardinality') and rule['count']>1:
                raise ValueError('Multiple required fillers need a collection projection')
            if rule['kind']=='some_values_from' or (
                    rule['kind'] in ('min_cardinality','exact_cardinality') and rule['count']==1):
                chosen.add(rule['property_id'])
        names = []
        types[cid] = dict(slots=names,tree_root=cid==root)
        for pid in sorted(chosen):
            p = props[pid]
            name = re.sub(r'(?<!^)(?=[A-Z])','_',pid).lower()
            if (p['domain']!=cid or name in mapping or not re.fullmatch('[a-z][a-z0-9_]*',name)
                    or name.startswith('model_')):
                raise ValueError('Ambiguous slot or incompatible owner')
            mapping[name] = pid
            names.append(name)
            if 'range' in p:
                visit(p['range'],stack+[cid])
                sub = ', '.join(types[p['range']]['slots'])
                slots[name] = dict(range=p['range'],inlined=True,
                    description=f"Copy the text for {p['label']} including {sub} together on one line")
            else:
                dtype = p['datatype']
                if dtype not in ('integer','string','date'):
                    raise ValueError('Unsupported literal type')
                hint = 'digits only, no separators' if dtype=='integer' else 'copy the exact source value'
                slots[name] = dict(range=dtype,description=f"{p['label']}, {hint}")
    visit(root,[])
    if requested-set(mapping.values()):
        raise ValueError('Disconnected requested fields')
    template = dict(id='https://example.org/v6/spires',name='v6_projection',
                    prefixes={'linkml':'https://w3id.org/linkml/','v6':'https://example.org/v6/'},
                    default_prefix='v6',imports=['linkml:types'],classes=types,slots=slots)
    return dict(root=root,mapping=mapping,template=template,schema_sha256=digest(schema))


def candidate_graph(schema,plan,source,bindings,candidate):
    """Accept only the complete projection on independently identified source spans."""
    if plan['schema_sha256']!=digest(schema):
        raise ValueError('Schema changed since template compilation')
    cells = {c['id']:c for c in source['table']['cells']}
    pages = {p['id']:p for p in source['paragraphs']}
    if len({cells[b['source_id']]['row'] for b in bindings.values() if b['source_id'] in cells})!=1:
        raise ValueError('Require a single table row')
    material = source_material(source)
    props = {p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
    graph = dict(entities=[],data_facts=[],object_facts=[],issues=[])
    classes = plan['template']['classes']
    keys = {c['id']:[path[0] for path in c['primary_key']] for c in schema['classes']
            if c['id'] in classes}
    expected = {pid for pid in plan['mapping'].values() if 'range' not in props[pid]}
    if set(bindings)!=expected:
        raise ValueError('Missing or extra literal bindings')

    def grounded(pid,raw):
        b = bindings.get(pid)
        if not b or not isinstance(raw,str) or not raw.strip():
            raise ValueError('No bound value for '+pid)
        sid,quote = b['source_id'],b['quote']
        if quote.strip().casefold() in ('','n/a','–','-','—') or quote not in material.get(sid,''):
            raise ValueError('Missing exact source span for '+pid)
        if sid in cells:
            cell = cells[sid]
            if (cell['row'] in source['table']['header_rows'] or len(cell['links'])>1
                    or quote!=cell['raw_text']):
                raise ValueError('Ambiguous table anchor')
        elif pages[sid]['kind']=='linked_passage':
            via = b.get('via')
            page = pages[sid]
            owner_cells = {bindings[k]['source_id'] for k in keys[props[pid]['domain']] if k in bindings}
            if (via not in cells or via not in owner_cells or cells[via]['links']!=[page['wiki_id']]
                    or via not in page['linked_cells'] or page['text'].count(quote)!=1):
                raise ValueError('Unverified passage anchor')
        elif quote!=pages[sid]['text'] or pages[sid].get('source_uid')!='title':
            raise ValueError('Unsupported metadata binding')
        ref = dict(source_id=sid,quote=quote)
        unit = None
        if props[pid]['datatype']=='integer':
            pattern = r'(?<![\w.,])(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?![\w.,])'
            hits = re.findall(pattern,quote)
            if len(hits)!=1 or not re.fullmatch(pattern,raw) or raw.replace(',','')!=hits[0].replace(',',''):
                raise ValueError('Unverified integer for '+pid)
            raw = raw.replace(',','')
            if props[pid].get('numeric_role')!='quantity' or not b.get('count_unit'):
                raise ValueError('Need a reviewed count unit')
            unit = dict(kind='count',unit=b['count_unit'],multiplier='1',evidence=[ref])
        elif raw!=quote:
            raise ValueError('Literal differs from source for '+pid)
        return raw,ref,unit

    def emit(cid,obj):
        names = classes[cid]['slots']
        if not isinstance(obj,dict) or set(obj)!=set(names):
            raise ValueError('Incomplete or unexpected fields for '+cid)
        eid = 'node'+str(len(graph['entities']))
        node = dict(id=eid,class_id=cid,evidence=[],label='')
        graph['entities'].append(node)
        labels = {}
        for slot in names:
            pid = plan['mapping'][slot]
            if 'range' in props[pid]:
                child = emit(props[pid]['range'],obj[slot])
                graph['object_facts'].append(dict(id='edge'+str(len(graph['object_facts'])),
                    subject=eid,predicate=pid,object=child['id'],evidence=child['evidence']))
                node['evidence'].extend(child['evidence'])
                labels[pid] = child['label']
            else:
                value,ref,unit = grounded(pid,obj[slot])
                graph['data_facts'].append(dict(id='value'+str(len(graph['data_facts'])),subject=eid,
                    predicate=pid,value=value,unit=unit,evidence=[ref]))
                node['evidence'].append(ref)
                labels[pid] = value
        node['label'] = ' / '.join(labels[k] for k in keys[cid])
        return node

    emit(plan['root'],candidate)
    graph,audit = normalize_graph_ids(graph,schema,source['context_id'])
    if audit['quarantined_references'] or audit['schema_boundary_omissions']:
        raise ValueError('Unresolved graph reference')
    canonicalize_fact_ids(graph,source['context_id'])
    graph = check_graph(graph,schema,material)
    if binding_issues(schema,graph) or validate_shapes(schema,enrich(schema,graph))['violations']:
        raise ValueError('Binding or shape violation')
    return graph
