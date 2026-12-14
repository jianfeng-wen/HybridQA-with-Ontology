"""Chronological issue ledger and selective routing. The index holds no old graph or QA labels."""
from collections import defaultdict
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from .domain_graph_v6 import validate_shapes
from .domain_kernel_v6 import schema_breaks
from .graph_bindings_v4 import binding_issues, path_values
from .graph_identity_v6 import exact_reference
from .schema_plans_v6 import passage_obligations, schema_plans
from .sequential_schema_v4 import digest


def header_view(source):
    table = source['table']
    return {'context_id':source['context_id'], 'table':{
        'header_rows':table['header_rows'],
        'cells':[{k:c[k] for k in ('id','column','row','raw_text')}
                 for c in table['cells'] if c['row'] in table['header_rows']]}}


def diagnose(schema, source, graph):
    """Independent findings may overlap. An isolated mention is a review hint, not an error."""
    table = source['table']
    cells = {c['id']:c for c in table['cells'] if c['row'] not in table['header_rows']}
    nodes = {e['id']:e for e in graph['entities']}
    connected = {f[k] for f in graph['object_facts'] for k in ('subject','object')}
    result = []

    def add(kind, subject, details, refs):
        addresses = sorted(set(refs) & cells.keys())
        item = dict(kind=kind, subject=subject, details=details, cells=addresses,
                    columns=sorted({cells[k]['column'] for k in addresses}))
        result.append(dict(item, id=digest([source['context_id'],item])))

    def locations(eid):
        return [r['source_id'] for r in nodes.get(eid,{}).get('evidence', [])]

    for issue in binding_issues(schema, graph):
        ids = issue.get('entities') or [issue['entity_id']]
        add(issue['code'], ids[0], issue, [cid for eid in ids for cid in locations(eid)])
    for eid, entity in nodes.items():
        if eid in connected:
            continue
        refs = [e['source_id'] for e in entity['evidence'] if e['source_id'] in cells
                and e['quote'].strip() and e['quote'] in cells[e['source_id']]['raw_text']]
        if refs:
            add('ISOLATED_ENTITY', eid, {'class':entity['class_id']}, refs)
    for violation in validate_shapes(schema, graph)['violations']:
        add('SHAPE', violation['entity'], violation, locations(violation['entity']))
    for claim in passage_obligations(schema, source, graph):
        if claim['status'] != 'cited':
            add('PASSAGE', claim['topics'][0] if len(claim['topics'])==1 else None,
                {k:claim[k] for k in ('predicate','passage','status','quote')}, claim['cells'])
    return list({x['id']:x for x in result}.values())


def eligible(schema, headers, issues):
    """A new foreign plan has to cover the exact column with an outstanding issue."""
    props = {p['id']:p for g in ('object_properties','data_properties') for p in schema.get(g, [])}
    matches = []
    for plan in schema_plans(schema, headers):
        if plan['status']!='candidate' or not set(plan['shared_origins'])-{headers['context_id']}:
            continue
        hits = set()
        for slot in plan['fields']:
            p = props[slot['predicate']]
            for issue in issues:
                if slot['column'] not in issue['columns']:
                    continue
                if issue['kind']=='IDENTITY_BINDING' and issue['details']['found']==0 and p.get('datatype'):
                    hits.add(issue['id'])
                if issue['kind']=='ISOLATED_ENTITY' and p.get('range'):
                    hits.add(issue['id'])
        if hits:
            matches.append({'plan':plan, 'issue_ids':sorted(hits)})
    return matches


def _key(match):
    p = match['plan']
    return (p['association'], tuple(sorted((f['predicate'],f['column']) for f in p['fields'])),
            tuple(sorted(p['keys'])), tuple(match['issue_ids']))


def key_challenge(previous, schema, graph, class_id):
    """Synthetic check only. Align the surviving literal on two previously distinct keys."""
    def keys(sc):
        return next(c['primary_key'] for c in sc['classes'] if c['id']==class_id)

    old, new = keys(previous), keys(schema)
    lost = [k for k in old if k not in new]
    if not lost or len(new)!=1 or new[0] not in old or len(new[0])!=1:
        return None
    ids = {e['id'] for e in graph['entities'] if e['class_id']==class_id}
    labels = [f for f in graph['data_facts'] if f['subject'] in ids and f['predicate']==new[0][0]]
    for a in labels:
        for b in labels:
            pair = [a['subject'],b['subject']]
            if a['value']==b['value'] or len(set(pair))!=2:
                continue
            different = False
            for key in lost:
                x,y = [path_values(graph, eid, key) for eid in pair]
                if len(x)==len(y)==1 and x!=y:
                    different = True
            if not different:
                continue
            simulated = dict(graph, data_facts=[dict(f,value=a['value']) if f is b else f
                                                for f in graph['data_facts']])
            def collision(sc):
                return any(set(x.get('entities', []))==set(pair) for x in binding_issues(sc,simulated))
            return dict(synthetic=True, entities=pair, key=new[0], lost=lost,
                        old_collision=collision(previous), new_collision=collision(schema))
    return None


class ImpactIndex:
    """Inspect changed header postings and signature dependencies before opening any old G."""
    def __init__(self):
        self.previous = {}
        self.history = {}
        self.headers = defaultdict(set)
        self.users = defaultdict(set)

    def register(self, sequence, source, graph, issues):
        if sequence in self.history:
            raise ValueError('Repeated historical sequence')
        view = header_view(source)
        self.history[sequence] = (view, issues)
        for c in view['table']['cells']:
            self.headers[exact_reference(c['raw_text'])].add(sequence)
        for node in graph['entities']:
            self.users[node['class_id']].add(sequence)
        for f in graph['object_facts'] + graph['data_facts']:
            self.users[f['predicate']].add(sequence)

    def _scan(self, numbers, schema):
        selected = []
        for n in sorted(numbers):
            headers, issues = self.history[n]
            old = {_key(m) for m in eligible(self.previous, headers, issues)}
            for match in eligible(schema, headers, issues):
                if _key(match) not in old:
                    selected.append(dict(match, origin=n))
        return selected

    def advance(self, schema, *, compare=False):
        """Call before registering the current round. Optional full scan only verifies routing."""
        def flatten(sc):
            return {e['id']:e for group in sc.values() for e in group}
        prior, current = flatten(self.previous), flatten(schema)
        changed = {k for k in prior.keys() | current.keys() if prior.get(k)!=current.get(k)}
        touched = set()
        for sc in (self.previous, schema):
            for group in ('object_properties','data_properties'):
                for p in sc.get(group, []):
                    if p['id'] in changed or p['domain'] in changed:
                        for ref in p.get('evidence', []):
                            if ':cell:0:' in ref['source_id']:
                                touched.update(self.headers.get(exact_reference(ref['quote']), set()))
        breaks = schema_breaks(self.previous, schema)
        blocked = sorted({n for b in breaks for n in self.users.get(b['id'], set())})
        selected = self._scan(touched, schema)
        if compare and selected != self._scan(self.history, schema):
            raise ValueError('Selective routing missed a candidate or replayed an unchanged plan')
        self.previous = schema
        return dict(changed=sorted(changed), header_candidates=sorted(touched), selected=selected,
                    signature_changes=breaks, migration_review=blocked,
                    possible_prior_contexts=len(self.history))


class ImpactObserver:
    """Rebuild the index from committed rounds in manifest order. Never feed it back to training."""
    version = 'read_only_impact_v1'

    def __init__(self, destination, initial_schema=None, *, archived=False):
        self.destination = Path(destination)
        self.index = ImpactIndex()
        self.index.previous = deepcopy(initial_schema or {})
        self.archived = archived
        self.previous_functions = None
        self.failed_at = None

    def observe(self, folder, n, source):
        if self.failed_at is not None:
            return
        try:
            self._record(Path(folder), n, deepcopy(source))
        except Exception as exc:
            # The index may be partially advanced. Never publish a later round with a gap.
            self.failed_at = n
            print(f'Impact observation stopped at {n}: {type(exc).__name__}: {exc}', file=sys.stderr)

    def _record(self, folder, n, source):
        def load(name):
            return json.loads((folder / name).read_text(encoding='utf-8'))
        receipt = load('result.json')
        schema = load('schema_adopted.json')
        graph = load('graph_adopted.json')
        functions_hash = digest(load('functions_adopted.json'))
        if (receipt['sequence'] != n or receipt['context_id'] != source['context_id']
                or graph['context_id'] != source['context_id'] or graph['schema_sha256'] != digest(schema)):
            raise ValueError('Unexpected checkpoint or graph identity')
        for field, expected in (('adopted_schema_sha256', digest(schema)),
                                ('adopted_functions_sha256', functions_hash)):
            if (not self.archived or field in receipt) and receipt.get(field)!=expected:
                raise ValueError('Adopted kernel differs from receipt')
        if self.previous_functions is not None and (
                receipt['previous_schema_sha256'] != digest(self.index.previous)
                or receipt['previous_functions_sha256'] != self.previous_functions):
            raise ValueError('Checkpoint chain changed')
        if source['table']['header_rows'] != [0]:
            raise ValueError('Unsupported header layout')
        routing = self.index.advance(schema)
        issues = diagnose(schema,source,graph)
        self.index.register(n,source,graph,issues)
        self.previous_functions = functions_hash
        report = dict(version=self.version, sequence=n, context_id=source['context_id'],
                      archived=self.archived, schema_sha256=digest(schema), functions_sha256=functions_hash,
                      graph_sha256=digest(graph), source_sha256=digest(source), routing=routing, issues=issues)
        self.destination.mkdir(parents=True,exist_ok=True)
        target = self.destination/f'{n:03d}.json'
        if target.exists():
            if json.loads(target.read_text(encoding='utf-8')) != report:
                raise ValueError('Observation differs from saved report')
            return
        # Publish only complete files. A competing writer cannot overwrite an observation.
        stream = NamedTemporaryFile('w', dir=self.destination, encoding='utf-8', delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
            os.link(temp, target)
        finally:
            temp.unlink(missing_ok=True)
