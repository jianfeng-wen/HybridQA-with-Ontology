"""Table-local binding of v6 SPIRES fields using prior evidence and relation roles."""
from collections import defaultdict
from copy import deepcopy
import re

from .domain_graph_v6 import validate_shapes
from .graph_bindings_v4 import binding_issues
from .graph_identity_v6 import canonicalize_fact_ids, exact_reference as norm, normalize_graph_ids
from .graph_policy_v6 import enrich
from .hybridqa_data import page_key
from .physical_units_v6 import check_graph
from .sequential_schema_v4 import digest, source_material
from .spires_v6 import compile_function


def function_plans(schema,functions):
    """Return reusable plans and explicit reasons for templates that need manual review."""
    plans,rejected = {},{}
    for fn in functions:
        fid = fn['id']
        if fid in plans or fid in rejected:
            raise ValueError('Duplicate function ID')
        try:
            plans[fid] = compile_function(schema,fn)
        except ValueError as exc:
            rejected[fid] = str(exc)
    return plans,rejected


def narrower(plan,catalog):
    """Remove only attributes. Never replace the root or drop a relationship to get a match."""
    def edges(spec):
        template = spec['template']
        return {spec['mapping'][name] for name,slot in template['slots'].items()
                if slot['range'] in template['classes']}
    return {k:v for k,v in catalog.items() if v['schema_sha256']==plan['schema_sha256']
            and v['root']==plan['root'] and edges(v)==edges(plan)
            and set(v['mapping'].values()) < set(plan['mapping'].values())}


def layout(source):
    table = source['table']
    if table['header_rows']!=[0]:
        raise ValueError('Expected one header row at index zero')
    cells = table['cells']
    if (len({c['id'] for c in cells})!=len(cells) or
            len({(c['row'],c['column']) for c in cells})!=len(cells)):
        raise ValueError('Duplicate cell identity or address')
    return {c['column']:norm(c['raw_text']) for c in cells if c['row']==0}


class ColumnIndex:
    """Store header support by distinct main page. No QA text, model answers or cell values."""
    def __init__(self,schema,examples):
        self.schema_sha256 = digest(schema)
        self.props = {p['id']:p for k in ('object_properties','data_properties') for p in schema[k]}
        self.classes = {c['id']:c for c in schema['classes']}
        self.headers = defaultdict(set)
        self.history = defaultdict(lambda:defaultdict(set))
        self.witnesses = defaultdict(lambda:defaultdict(set))
        self.ranges = defaultdict(set)
        self.pages = set()
        verified = {}
        for source,graph in examples:
            if source['context_id']!=graph['context_id']:
                raise ValueError('Source and graph differ')
            labels = layout(source)
            cells = {c['id']:c for c in source['table']['cells']}
            page = page_key(source['table'])
            self.pages.add(page)
            verified.update({k:labels[c['column']] for k,c in cells.items() if not c['row']})
            nodes = {e['id']:e for e in graph['entities']}
            anchors = defaultdict(set)
            for eid,e in nodes.items():
                for ev in e['evidence']:
                    c = cells.get(ev['source_id'])
                    if (c and c['row'] and c['raw_text'].strip() and c['raw_text']==ev['quote']
                            and len(c['links'])<=1):
                        anchors[eid].add(c['id'])
            for f in graph['data_facts']+graph['object_facts']:
                if f['id'].startswith('Axiom_') or f['predicate'] not in self.props:
                    continue
                for ev in f['evidence']:
                    c = cells.get(ev['source_id'])
                    if (c and c['row'] and c['raw_text'].strip() and c['raw_text']==ev['quote']
                            and len(c['links'])<=1 and labels.get(c['column'])):
                        self.history[f['predicate']][labels[c['column']]].add(page)
                        role = self.props[f['predicate']]
                        if not role.get('range'):
                            continue
                        h = labels[c['column']]
                        self.ranges[h].add(role['range'])
                        subject,target = f['subject'],f['object']
                        if (nodes[subject]['class_id']==role['domain']
                                and nodes[target]['class_id']==role['range']
                                and c['id'] in anchors[target]
                                and any(cells[k]['row']==c['row'] and k!=c['id'] for k in anchors[subject])):
                            self.witnesses[f['predicate']][h].add(page)
        for pid,p in self.props.items():
            for ref in p.get('evidence',[]):
                name = norm(ref['quote'])
                if name and verified.get(ref['source_id'])==name:
                    self.headers[pid].add(name)

    def leaves(self,plan):
        """Keep the incoming relation for each name slot, e.g. captain versus manager."""
        if plan['schema_sha256']!=self.schema_sha256:
            raise ValueError('Incompatible schema projection')
        roles = {}
        def walk(cid,via):
            for field in plan['template']['classes'][cid]['slots']:
                pid = plan['mapping'][field]
                prop = self.props[pid]
                if 'range' in prop:
                    walk(prop['range'],pid)
                else:
                    key = self.classes[cid].get('primary_key')
                    roles[pid] = via if key==[[pid]] else None
        walk(plan['root'],None)
        return roles

    def labels(self,pid,via,mode):
        if mode=='history':
            return set(self.history[pid])
        if mode not in ('schema','role'):
            raise ValueError('Unknown matching policy')
        p = self.props[pid]
        owner = p['domain']
        key = self.classes[owner].get('primary_key')==[[pid]]
        if via:
            # A key typed as Person may refer to multiple unrelated people on the same row.
            # Direct role headers override entity-level aliases, including noisy historical ones.
            explicit = self.headers[via] | {norm(self.props[via]['label'])}
            if self.headers[via]:
                return explicit
            # No direct header. A specific type name is usable only when the relation
            # has actually been observed on that header, or the schema cites that key.
            labels = explicit | self.headers[pid]
            if mode=='role':
                labels |= {h for h,pages in self.history[via].items() if len(pages)>=2
                           and self.history[pid].get(h,set()) & pages}
            return labels
        labels = self.headers[pid] | {norm(p['label'])}
        if key:
            labels.add(norm(owner))
        if mode=='role':
            labels |= {h for h,pages in self.history[pid].items() if len(pages)>=2}
        return labels

    def review(self,plan,source,decision):
        """Guard against accidental transfer of a name slot across roles or entity types."""
        if decision['status']!='bound':
            return decision['status']
        headers = layout(source)
        roles = {p:v for p,v in self.leaves(plan).items() if v}
        relations = {p for p in plan['mapping'].values() if self.props[p].get('range')}
        if relations-set(roles.values()):
            return 'unverified_path'
        for field,via in roles.items():
            label = headers[decision['columns'][field]]
            if not self.witnesses[via]:
                return 'no_row_witness'
            if self.ranges[label]-{self.props[via]['range']}:
                return 'conflicting_types'
            if label not in self.witnesses[via] and label!=norm(self.props[via]['label']):
                return 'unverified_header'
        return 'candidate'

    def bind(self,plan,source,mode='role'):
        if page_key(source['table']) in self.pages:
            raise ValueError('Do not score a training page')
        headers = layout(source)
        candidates,assignment = {},{}
        for pid,via in self.leaves(plan).items():
            aliases = self.labels(pid,via,mode)
            hits = [i for i,name in headers.items() if name and name in aliases]
            candidates[pid] = dict(role=via,columns=hits)
            if len(hits)==1:
                assignment[pid] = hits[0]
        if any(len(row['columns'])>1 for row in candidates.values()):
            status = 'ambiguous'
        elif len(assignment)!=len(candidates):
            status = 'missing'
        elif len(set(assignment.values()))!=len(assignment):
            status = 'collision'
        else:
            status = 'bound'
        decision = dict(status=status,mode=mode,candidates=candidates,columns=assignment if status=='bound' else {},
                        context=source['context_id'],headers=digest(headers),plan=digest(plan))
        if status=='bound' and mode=='role':
            reason = self.review(plan,source,decision)
            if reason!='candidate':
                decision.update(status=reason,columns={})
        return decision

    def fill_rows(self,plan,decision,source,units=None):
        """Only the current role policy can authorize a previously proposed binding."""
        if decision['status']!='bound':
            return
        if self.bind(plan,source)!=decision:
            raise ValueError('Stale binding decision or unsupported policy')
        yield from _fill_rows(plan,decision['columns'],source,units)

    def conflicts(self,plan,source,graph):
        """Audit edge citations when S has an explicit role header. Never modify a fact."""
        if source['context_id']!=graph['context_id']:
            raise ValueError('Cannot inspect a different graph')
        headers = layout(source)
        cells = {c['id']:c for c in source['table']['cells']}
        findings = []
        for pid,role in self.leaves(plan).items():
            if not role or not self.headers[role]:
                continue
            expected = self.labels(pid,role,'role')
            for f in graph['object_facts']:
                if f['predicate']!=role:
                    continue
                cited = {cells[r['source_id']]['column'] for r in f['evidence']
                         if r['source_id'] in cells and cells[r['source_id']]['row']
                         and cells[r['source_id']]['raw_text']==r['quote']}
                if cited and not any(headers[c] in expected for c in cited):
                    findings.append(dict(fact=f['id'],role=role,cited=sorted(headers[c] for c in cited),
                                         expected=sorted(expected)))
        return findings


def _fill_rows(plan,columns,source,units):
    """Return a complete table candidate or a refusal. Never shift missing cells across rows."""
    rows = defaultdict(dict)
    for c in source['table']['cells']:
        if c['row']:
            rows[c['row']][c['column']] = c
    template = plan['template']
    for n,row in sorted(rows.items()):
        bindings,values = {},{}
        reason = None
        for field,slot in template['slots'].items():
            if slot['range'] in template['classes']:
                continue
            pid = plan['mapping'][field]
            cell = row.get(columns[pid])
            if not cell or norm(cell['raw_text']) in ('','-','–','—','n/a','unknown','tba','?','none','tbc'):
                reason = 'missing_value'
                break
            if len(cell['links'])>1:
                reason = 'multiple_links'
                break
            text = cell['raw_text']
            if slot['range']=='string' and re.search(
                    r'\s(?:/|&|and|\||,)\s|;|\b(?:home|away) kit\b',text,re.I):
                # Single-filler projections cannot distinguish a list from a complex proper name.
                reason = 'review_compound'
                break
            binding = dict(source_id=cell['id'],quote=text)
            if slot['range']=='integer':
                if not (units or {}).get(pid) or not re.fullmatch(r'[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+',text):
                    reason = 'quantity_review'
                    break
                binding['count_unit'] = units[pid]
                text = text.replace(',','')
            bindings[pid] = binding
            values[field] = text
        if reason:
            yield dict(row=n,status=reason)
            continue
        def build(cid):
            result = {}
            for field in template['classes'][cid]['slots']:
                target = template['slots'][field]['range']
                result[field] = build(target) if target in template['classes'] else values[field]
            return result
        yield dict(row=n,status='candidate',bindings=bindings,candidate=build(plan['root']))


def table_graph(schema,source,parts):
    """Revalidate the union. Only combine exact shared keys supported by compatible local links."""
    raw = dict(entities=[],data_facts=[],object_facts=[],issues=[])
    for part in parts:
        for group in ('entities','object_facts','data_facts'):
            raw[group].extend(deepcopy(part[group]))
    merged,audit = normalize_graph_ids(raw,schema,source['context_id'])
    if audit['quarantined_references'] or audit['schema_boundary_omissions']:
        raise ValueError('Unresolved table graph')
    canonicalize_fact_ids(merged,source['context_id'])
    graph = check_graph(merged,schema,source_material(source))
    cells = {c['id']:c for c in source['table']['cells']}
    keys = {c['id']:c.get('primary_key') for c in schema['classes']}
    types = {e['id']:e['class_id'] for e in graph['entities']}
    links = defaultdict(set)
    for f in graph['data_facts']:
        if keys[types[f['subject']]]==[[f['predicate']]]:
            for ref in f['evidence']:
                links[f['subject']].update(cells[ref['source_id']]['links'])
    if any(len(group)>1 for group in links.values()):
        raise ValueError('Same key refers to multiple pages')
    if binding_issues(schema,graph) or validate_shapes(schema,enrich(schema,graph))['violations']:
        raise ValueError('Table graph violates keys or shapes')
    return graph
