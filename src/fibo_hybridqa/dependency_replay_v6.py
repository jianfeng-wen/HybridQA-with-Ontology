"""Offline invalidation at graph and tool-call granularity. No acceptance decisions."""
from collections import defaultdict
from copy import deepcopy

from .graph_bindings_v4 import binding_issues
from .graph_policy_v6 import enrich
from .oak_runtime_v6 import run_function
from .program_contract_v6 import validate_program
from .sequential_schema_v4 import digest


FACTS = ('object_facts','data_facts')
STATIC_OPS = {'lookup_entities','select_ids','traverse_relations','filter_relation_connected',
              'project_properties','column_values','aggregate_values','filter_numeric','filter_categorical'}


def explicit_graph(graph):
    """Recover asserted inputs before any deletion. Never recursively support an old inferred edge."""
    derived = {r['fact_id'] for r in graph.get('axiom_derivations',[])}
    ids = [f['id'] for k in FACTS for f in graph[k]]
    if len(set(ids))!=len(ids) or {k for k in ids if k.startswith('Axiom_')}!=derived:
        raise ValueError('Ambiguous facts or missing derivation records')
    return {'entities':deepcopy(graph['entities']),
            **{k:[deepcopy(f) for f in graph[k] if f['id'] not in derived] for k in FACTS}}


def terms(value):
    if isinstance(value,dict):
        for k,v in value.items():
            yield k
            yield from terms(v)
    elif isinstance(value,list):
        for v in value:
            yield from terms(v)
    elif isinstance(value,str):
        yield value


class SchemaIndex:
    """Watch named rules in both directions, including additions with no old materialisation."""
    def __init__(self, schema):
        self.items = {p['id']:p for group in schema.values() for p in group}
        if len(self.items)!=sum(map(len,schema.values())):
            raise ValueError('Ambiguous schema IDs')
        self.hashes = {k:digest(p) for k,p in self.items.items()}
        self.rules = {c['id'] for c in schema['constraints']}
        self.edges = defaultdict(set)
        self.children = defaultdict(set)
        self.constraints = defaultdict(set)
        for k,p in self.items.items():
            for name in ('equivalent_classes','equivalent_properties','inverse_properties'):
                for target in p.get(name,[]):
                    self.edges[k].add(target)
                    self.edges[target].add(k)
            for name in ('parents','superproperties','primary_key','comparison_keys','period_path'):
                self.edges[k].update(terms(p.get(name,[])))
            for parent in p.get('parents',[])+p.get('equivalent_classes',[]):
                self.children[parent].add(k)
            for name in ('domain','range'):
                if p.get(name):
                    self.edges[k].add(p[name])
        for c in schema['constraints']:
            self.constraints[c['class_id']].add(c['id'])

    def watch(self, roots, *, function=False):
        todo, seen = list(roots), set()
        while todo:
            item = todo.pop()
            if item in seen:
                continue
            seen.add(item)
            todo.extend(self.edges.get(item,()))
            if function:
                todo.extend(self.children.get(item,()))
        if not function:
            seen.update({c for k in seen for c in self.constraints.get(k,())})
        # Preserve schema order for deterministic key resolution and constraint reports.
        return [(k,h) for k,h in self.hashes.items() if k in seen]

    def graph(self, base):
        roots = {e['class_id'] for e in base['entities']}
        roots.update(f['predicate'] for group in FACTS for f in base[group])
        if roots-self.items.keys():
            raise ValueError('Migration required for orphaned graph terms')
        return self.watch(roots)

    def function(self, fn):
        if not fn:
            return []
        if (any(step['operator'] not in STATIC_OPS for step in fn['steps'])
                or any(p['kind'] not in ('number','string','boolean') for p in fn['parameters'])):
            return list(self.hashes.items())
        roots = set(fn['schema_dependencies']) | (set(terms(fn['steps']+fn['parameters'])) & self.items.keys())
        return self.watch(roots,function=True)


def materialize(schema, base):
    if base.get('axiom_derivations') or any(
            f['id'].startswith('Axiom_') for group in FACTS for f in base[group]):
        raise ValueError('Use explicit_graph before materialisation')
    graph = enrich(schema,base)
    graph['binding_issues'] = binding_issues(schema,graph)
    return graph


def execute(schema, fn, graph, args):
    if fn is None:
        return {'status':'missing_function'}
    if set(fn['schema_dependencies'])-{p['id'] for group in schema.values() for p in group}:
        return {'status':'missing_schema'}
    try:
        validate_program(fn,schema)
        result = run_function(fn,args,schema,graph,prepared=True)
    except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,SyntaxError) as exc:
        return {'status':'error','error':type(exc).__name__,'detail':digest(str(exc))}
    # fact_ids may omit edges used as filters. Include the entire accessed relation
    # family as a conservative dependency, even for an empty answer.
    refs = set(result['fact_ids'])
    predicates = set(fn['schema_dependencies']) | set(terms(fn['steps']))
    edges = [f for f in graph['object_facts'] if f['predicate'] in predicates]
    proof = {r['fact_id']:r for r in graph['axiom_derivations']}
    facts = {f['id']:f for group in FACTS for f in graph[group]}
    facts.update({'entity:'+e['id']:e for e in graph['entities']})
    todo = list(refs | {f['id'] for f in edges})
    lineage = {}
    while todo:
        key = todo.pop()
        if key in lineage:
            continue
        lineage[key] = [facts.get(key),proof.get(key)]
        if key in proof:
            todo.append(proof[key]['source_fact_id'])
    unsupported = sorted(k for k,(row,_) in lineage.items() if row is not None and
                         not any(r.get('source_id') and str(r.get('quote') or '').strip()
                                 for r in row.get('evidence',[])))
    status = 'review_evidence' if unsupported else 'empty' if result['empty'] else 'ok'
    return dict(status=status, unsupported=unsupported, value=digest(result['value']),
                evidence=digest(lineage), trace=digest(result), support_ids=sorted(refs))


def delta(previous, current):
    if previous is None:
        return 'new'
    if previous==current:
        return 'unchanged'
    for k in ('status','value','evidence','trace'):
        if previous.get(k)!=current.get(k):
            return k
    return 'error_detail'


class Replay:
    """One immutable context per key. Reuse only within this process and code version."""
    def __init__(self):
        self.graphs = {}
        self.receipts = {}
        self.functions = {}

    def advance(self, schema, functions, contexts, *, full=False):
        index = SchemaIndex(schema)
        lib = {f['id']:f for f in functions}
        if len(lib)!=len(functions):
            raise ValueError('Ambiguous function IDs')
        watches = {k:(digest(f),digest(index.function(f))) for k,f in lib.items()}
        affected = []
        for fid in sorted(watches.keys() | self.functions.keys()):
            if fid not in watches:
                affected.append(dict(function=fid,change='removed'))
            elif fid not in self.functions:
                affected.append(dict(function=fid,change='new'))
            elif watches[fid]!=self.functions[fid]:
                change = 'definition' if watches[fid][0]!=self.functions[fid][0] else 'schema'
                affected.append(dict(function=fid,change=change))
        graphs, receipts, events, builds = {}, {}, [], []
        for key, (base, calls) in contexts.items():
            old = self.graphs.get(key)
            scope = index.graph(base)
            version = (digest(base),digest(scope))
            if full or old is None or old['version']!=version:
                graph = materialize(schema,base)
                fingerprint = digest(graph)
                diagnostics = {kind:sorted({i.get('constraint_id',i.get('code')) for i in graph[kind]})
                               for kind in ('constraint_issues','binding_issues')}
                builds.append(dict(context=key, changed=old is None or old['hash']!=fingerprint,
                                   base_changed=old is None or old['version'][0]!=version[0],
                                   diagnostics=diagnostics))
                # Primary keys, matching roles and datatypes can change the runtime adapter
                # even when the list of materialised facts remains unchanged.
                runtime = digest([(k,h) for k,h in scope if k not in index.rules])
                graphs[key] = dict(version=version,graph=graph,hash=fingerprint,runtime=runtime)
            else:
                graphs[key] = old
            for pos,call in enumerate(calls):
                ident = (key,pos)
                fid = call['function_id']
                before = self.receipts.get(ident)
                definition,dependencies = watches.get(fid,(None,None))
                signature = {'G':graphs[key]['hash'], 'S_graph':graphs[key]['runtime'],
                             'F':definition, 'S_function':dependencies,
                             'call':digest([fid,call['arguments']])}
                reasons = [k for k,v in signature.items() if before is None or before['signature'][k]!=v]
                if full or reasons:
                    result = execute(schema,lib.get(fid),graphs[key]['graph'],call['arguments'])
                    events.append(dict(context=key,position=pos,function=fid,reasons=reasons,
                                       effect=delta(before and before['result'],result)))
                    receipts[ident] = dict(signature=signature,result=result)
                else:
                    receipts[ident] = before
        self.graphs, self.receipts, self.functions = graphs, receipts, watches
        exercised = {e['function'] for e in events}
        for item in affected:
            item['exercised'] = item['function'] in exercised
        return dict(builds=builds,events=events,affected=affected)

    def fingerprints(self):
        return ({k:v['hash'] for k,v in self.graphs.items()},
                {k:v['result'] for k,v in self.receipts.items()})
