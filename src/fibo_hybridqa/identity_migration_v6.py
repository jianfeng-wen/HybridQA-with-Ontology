"""Experimental page-scoped identity migration for merged Stadium nodes."""
from collections import defaultdict
from copy import deepcopy
import re

from .constraint_diagnosis_v6 import source_partitions
from .graph_bindings_v4 import binding_issues
from .graph_identity_v6 import canonicalize_fact_ids, normalize_graph_ids
from .physical_units_v6 import check_graph
from .sequential_schema_v4 import digest, source_material

LINKED = 'LinkedStadium'
KEY = 'stadiumPage'


def page_reference(page):
    return dict(source_id=page['id']+':wiki_id', quote=page['wiki_id'])


def material(source):
    """Expose existing link metadata separately from passage text. Never quote a URL as prose."""
    result = source_material(source)
    for p in source['paragraphs']:
        if p['kind'] == 'linked_passage':
            ref = page_reference(p)
            if ref['source_id'] in result:
                raise ValueError('Duplicate metadata ID')
            result[ref['source_id']] = ref['quote']
    return result


def extend_schema(schema, refs):
    sc = deepcopy(schema)
    if not refs or {LINKED, KEY}.intersection(x['id'] for group in sc.values() for x in group):
        raise ValueError('Require a fresh projection and real page references')
    stadium = next(x for x in sc['classes'] if x['id']=='Stadium')
    name = next(x for x in sc['data_properties'] if x['id']=='stadiumName')
    if stadium['primary_key'] != [['stadiumName']]:
        raise ValueError('Reassess the source key before migration')
    sc['classes'].append(dict(stadium, id=LINKED, label='Stadium with verified page identity',
                              description='A stadium distinguished within this source by an anchored article.',
                              parents=['Stadium'], equivalent_classes=[], primary_key=[[KEY]],
                              origin='modeling_inference', evidence=deepcopy(refs)))
    sc['data_properties'].append(dict(name, id=KEY, domain=LINKED, label='Stadium article reference',
                                      description='Exact local Wikipedia link in the source metadata.',
                                      semantic_role='stadium_page', equivalent_properties=[], superproperties=[],
                                      origin='modeling_inference', evidence=deepcopy(refs)))
    return sc


class Anchors:
    def __init__(self, source):
        self.source = source
        self.pages = {p['id']:p for p in source['paragraphs'] if p['kind']=='linked_passage'}
        self.cells = {c['id']:c for c in source['table']['cells']}
        self.rows = defaultdict(dict)
        for c in self.cells.values():
            row = self.rows[c['row']]
            if c['column'] in row:
                raise ValueError('Duplicate cell address')
            row[c['column']] = c
        self.venue = self.column({'stadium','venue','ground','arena','home stadium'})
        self.location = self.column({'location','city'})
        self.capacity = self.column({'capacity','stadium capacity'})
        self.team = self.column({'team','club'})

    def column(self, names):
        matches = [j for j,c in self.rows[0].items() if c['raw_text'].strip().casefold() in names]
        return matches[0] if len(matches)==1 else None

    def verified_cells(self, page, col):
        if col is None:
            return []
        return [c for key in page['linked_cells'] if (c := self.cells.get(key))
                and c['row']>0 and c['column']==col and c['links']==[page['wiki_id']]]

    def partitions(self, facts):
        groups = source_partitions(self.source, facts)
        by_wiki = {p['wiki_id']:p for p in self.pages.values()}
        parts = {}
        for group in groups:
            wiki = group['wiki']
            page = by_wiki[wiki]
            cells = self.verified_cells(page, self.venue)
            if (not cells or len({c['row'] for c in cells}) != len(group['rows'])
                    or page['text'].strip().casefold() in ('','n/a','unknown')):
                return {}
            parts[wiki] = page
        return parts

    def unlinked(self, cell, parts):
        """Require unique joint agreement within the whole table, not just the proposed split."""
        if cell['links'] or None in (self.venue, self.location, self.capacity):
            return None

        def signature(row):
            cols = [self.venue, self.location, self.capacity]
            if any(j not in row for j in cols):
                return None
            values = tuple(row[j]['raw_text'].strip().casefold() for j in cols)
            if (any(v in ('', '-', '–', '?', 'n/a', 'unknown') for v in values)
                    or not values[-1].replace(',', '').isdigit()):
                return None
            return values

        key = signature(self.rows[cell['row']])
        if not key:
            return None
        candidates = {w for i,row in self.rows.items() if i and signature(row)==key
                      for w in row[self.venue]['links']}
        if len(candidates)!=1:
            return None
        wiki = candidates.pop()
        if wiki in parts and any(signature(self.rows[c['row']]) == key
                                 for c in self.verified_cells(parts[wiki], self.venue)):
            return wiki
        return None

    def route(self, fact, ref, parts, nodes, bridges):
        sid = ref['source_id']
        team_rows = set()
        if fact['predicate']=='homeGround':
            for ev in nodes[fact['subject']]['evidence']:
                cell = self.cells.get(ev['source_id'])
                if cell and cell['column']==self.team and cell['row']:
                    team_rows.add(cell['row'])
                page = self.pages.get(ev['source_id'])
                if page:
                    team_rows.update(c['row'] for c in self.verified_cells(page,self.team))
            if len(team_rows)!=1:
                return None, 'ambiguous_club'
        if sid in self.pages:
            page = self.pages[sid]
            if page['wiki_id'] in parts:
                if team_rows and not team_rows.intersection(
                        c['row'] for c in self.verified_cells(page,self.venue)):
                    return None, 'wrong_club_row'
                return page['wiki_id'], 'venue_passage'
            if (bridges and fact['predicate']=='homeGround'
                    and sid in {r['source_id'] for r in nodes[fact['subject']]['evidence']}):
                # An incoming edge can be cited by the club article on the same row.
                anchors = self.verified_cells(page, self.team)
                if len(anchors)==1:
                    cell = self.rows[anchors[0]['row']].get(self.venue)
                    if cell:
                        for wiki, p in parts.items():
                            if cell in self.verified_cells(p, self.venue):
                                return wiki, 'club_passage_row'
            return None, 'unbound_passage'
        cell = self.cells.get(sid)
        if not cell or not cell['row']:
            return None, 'no_row'
        if team_rows and cell['row'] not in team_rows:
            return None, 'wrong_club_row'
        venue = self.rows[cell['row']].get(self.venue)
        if not venue:
            return None, 'missing_venue'
        if cell!=venue and not (fact['predicate']=='stadiumCapacity' and cell['column']==self.capacity):
            return None, 'wrong_column'
        for wiki, p in parts.items():
            if venue in self.verified_cells(p, self.venue):
                return wiki, 'venue_cell' if venue==cell else 'same_row'
        if bridges and venue==cell and fact['predicate']=='homeGround':
            wiki = self.unlinked(cell, parts)
            if wiki:
                return wiki, 'unique_name_location_capacity'
        return None, 'no_anchor'


def proposals(graph, anchors):
    grouped = defaultdict(list)
    for f in graph['object_facts']:
        if f['predicate']=='stadiumCity':
            grouped[f['subject']].append(f)
    selected = {}
    for e in graph['entities']:
        if e['class_id']!='Stadium':
            continue
        facts = grouped[e['id']]
        if len({f['object'] for f in facts}) > 1:
            parts = anchors.partitions(facts)
            if parts:
                selected[e['id']] = parts
    return selected


def capacity_unit(fact, anchors):
    """A count can cite the column and its own numeric cell, never a different data row."""
    unit = fact.get('unit')
    if not unit:
        return unit
    if fact['predicate']!='stadiumCapacity':
        raise ValueError('Unreviewed unit migration')
    header = anchors.rows[0].get(anchors.capacity)
    if (not header or unit['kind']!='count' or unit['unit']!='people' or unit['multiplier']!='1'
            or not any(r['source_id']==header['id'] and r['quote']==header['raw_text']
                       for r in unit['evidence'])):
        raise ValueError('Capacity unit needs an explicit count header')
    evidence = [dict(source_id=header['id'], quote=header['raw_text'])]
    for ref in fact['evidence']:
        cell = anchors.cells.get(ref['source_id'])
        if cell:
            if (cell['column']!=anchors.capacity or ref['quote']!=cell['raw_text']
                    or ref['quote'].replace(',','')!=fact['value']):
                raise ValueError('Conflicting table quantity')
            evidence.append(deepcopy(ref))
        elif not re.search(r'(?<!\d)'+re.escape(fact['value'])+r'(?!\d)',ref['quote'].replace(',','')):
            raise ValueError('Unverified passage quantity')
    return dict(unit, evidence=evidence)


def migrate(schema, graph, source, *, bridges=True):
    """Produce an auditable projection. Isolate unassignable facts without touching source records."""
    if any(f['id'].startswith('Axiom_') for f in graph['object_facts']+graph['data_facts']):
        raise ValueError('Migrate explicit facts then rematerialize')
    anchors = Anchors(source)
    nodes = {e['id']:e for e in graph['entities']}
    selected = proposals(graph, anchors)
    wikis = [w for parts in selected.values() for w in parts]
    if not selected or len(set(wikis))!=len(wikis):
        raise ValueError('No safe partition or shared target across proposals')
    cid = source['context_id']
    raw = dict(entities=[], data_facts=[], object_facts=[], issues=[])
    lookup, lineage, review = {}, [], []
    for old, parts in selected.items():
        for wiki, page in parts.items():
            ref = page_reference(page)
            tmp = 'child'+str(len(lookup))
            lookup[old,wiki] = tmp
            raw['entities'].append(dict(id=tmp, label=wiki, class_id=LINKED, evidence=[ref]))
            raw['data_facts'].append(dict(id='key'+tmp, subject=tmp, predicate=KEY, value=wiki,
                                          evidence=[ref], unit=None))
    # Canonicalize new entities only. Preserve unrelated IDs in the historical graph.
    added, audit = normalize_graph_ids(raw, schema, cid)
    if audit['quarantined_references'] or len(added['entities'])!=len(lookup):
        raise ValueError('New identities collided')
    by_page = {f['value']:f['subject'] for f in added['data_facts']}
    if set(by_page)!=set(wikis) or set(by_page.values()).intersection(nodes):
        raise ValueError('Page identity collision')
    out = dict(entities=[deepcopy(e) for k,e in nodes.items() if k not in selected]+added['entities'],
               data_facts=added['data_facts'], object_facts=[], issues=[])
    children = {e['id']:e for e in added['entities']}
    for group in ('object_facts','data_facts'):
        for f in graph[group]:
            fields = [k for k in ('subject','object') if f.get(k) in selected]
            if not fields:
                out[group].append(deepcopy(f))
                continue
            if len(fields)!=1:
                raise ValueError('Cannot move both endpoints independently')
            key, = fields
            old = f[key]
            routes = defaultdict(list)
            methods = defaultdict(set)
            for ref in f['evidence']:
                wiki, method = anchors.route(f, ref, selected[old], nodes, bridges)
                routes[wiki].append(ref)
                methods[wiki].add(method)
            if not routes or None in routes or (len(routes)>1 and f['predicate']!='stadiumName'):
                review.append(dict(fact=f['id'], predicate=f['predicate'],
                                   reasons=sorted(set().union(*methods.values()))))
                continue
            for wiki, refs in routes.items():
                new = deepcopy(f)
                new[key] = by_page[wiki]
                new['evidence'] = deepcopy(refs)
                new['id'] = 'moved'+str(len(lineage))
                if f.get('unit'):
                    new['unit'] = capacity_unit(f, anchors)
                if f['predicate']=='stadiumName':
                    if any(f['value']!=r['quote'] for r in refs):
                        if len(refs)!=1 or refs[0]['source_id'] not in anchors.cells:
                            raise ValueError('Ambiguous name change')
                        cell = anchors.cells[refs[0]['source_id']]
                        if refs[0]['quote']!=cell['raw_text']:
                            raise ValueError('Name is not the complete anchored cell')
                        new['value'] = cell['raw_text']
                    child = children[new[key]]
                    child.update(label=new['value'], evidence=child['evidence']+deepcopy(refs))
                out[group].append(new)
                lineage.append(dict(before=f['id'], after=new['id'], old=old, child=by_page[wiki],
                                    wiki=wiki, predicate=f['predicate'], endpoint=key,
                                    methods=sorted(methods[wiki]), changed_value=f.get('value')!=new.get('value'),
                                    unit_rebound=f.get('unit')!=new.get('unit')))
    names = [f['subject'] for f in out['data_facts'] if f['predicate']=='stadiumName' and f['subject'] in children]
    if sorted(names)!=sorted(children):
        raise ValueError('A child lacks its own unambiguous name')
    fact_map = canonicalize_fact_ids(out, cid)
    for item in lineage:
        item['after'] = fact_map[item['after']]
    if len({item['after'] for item in lineage})!=len(lineage):
        raise ValueError('Migration collapsed independent assertions')
    checked = check_graph(out, schema, material(source))
    new_issues = [issue for issue in binding_issues(schema,checked) if issue not in binding_issues(schema,graph)]
    if new_issues:
        raise ValueError('Migration introduced key violations')
    return checked, dict(context=cid, input=digest(graph), output=digest(checked),
                         schema=digest(schema), source=digest(source),
                         mapping={old:{w:by_page[w] for w in parts} for old,parts in selected.items()},
                         lineage=lineage, review=review)


def resolve_page(schema, source, graph, record, wiki):
    """Require a current, complete migration before a page-qualified query can run."""
    if (record['review'] or record['schema']!=digest(schema) or record['source']!=digest(source)
            or record['context']!=source['context_id'] or record['output']!=digest(graph)):
        raise ValueError('Stale or incomplete migration')
    ids = [f['subject'] for f in graph['data_facts'] if f['predicate']==KEY and f['value']==wiki]
    expected = [v[wiki] for v in record['mapping'].values() if wiki in v]
    if len(ids)!=1 or ids!=expected:
        raise ValueError('Unknown or ambiguous page in this context')
    return ids[0]


def city_alias(source, fact, value):
    """An alias must point back to the exact article cited by the canonical city name."""
    anchors = Anchors(source)
    norm = value.strip().casefold()
    if not norm:
        return False
    for ev in fact['evidence']:
        page = anchors.pages.get(ev['source_id'])
        if not page or ev['quote']!=fact['value']:
            continue
        lead = page['text'].split(' . ',1)[0].casefold()
        if not lead.startswith(fact['value'].casefold()+' '):
            continue
        if not re.search(r'(?<!\w)'+re.escape(norm)+r'(?!\w)',lead):
            continue
        if any(c['raw_text'].strip().casefold()==norm for c in anchors.verified_cells(page,anchors.location)):
            return True
    return False


def resolve_name(schema, source, graph, record, name, city=None, *, aliases=False):
    """Exact, context-local lookup. Never choose the first of several same-name venues."""
    def norm(text):
        return ' '.join(text.casefold().split())
    matches = {f['subject'] for f in graph['data_facts']
               if f['predicate']=='stadiumName' and norm(f['value'])==norm(name)}
    if city is not None:
        city_ids = {f['object'] for f in graph['object_facts']
                    if f['predicate']=='stadiumCity' and f['subject'] in matches}
        cities = {f['subject'] for f in graph['data_facts']
                  if f['predicate']=='cityName' and f['subject'] in city_ids and (
                      norm(f['value'])==norm(city) or (aliases and city_alias(source,f,city)))}
        matches &= {f['subject'] for f in graph['object_facts']
                    if f['predicate']=='stadiumCity' and f['object'] in cities}
    if len(matches)!=1:
        return dict(status='ambiguous' if matches else 'unknown')
    pages = [f['value'] for f in graph['data_facts']
             if f['predicate']==KEY and f['subject'] in matches]
    if len(pages)!=1:
        return dict(status='unscoped')
    if resolve_page(schema, source, graph, record, pages[0]) not in matches:
        raise ValueError('Page resolves to a different entity')
    return dict(status='resolved', stadium_page=pages[0])


def scoped_function(fn):
    """Replace a single initial stadium name lookup with a page-qualified equality filter."""
    adapted = deepcopy(fn)
    first = adapted['steps'][0]
    args = first['arguments']
    if (first['operator']!='lookup_entities' or args.get('entity_types')!=['Stadium']
            or args.get('name_query')!={'$param':'stadium_name'} or set(args)!={'entity_types','name_query'}):
        raise ValueError('Unsupported lookup')
    parameter, = [p for p in adapted['parameters'] if p['name']=='stadium_name']
    parameter.update(name='stadium_page', description='Verified stadium article path from the table.',
                     slot=dict(type='string', description='Exact article path.', enum=None))
    first['arguments'] = dict(entity_types=[LINKED], property_filters={KEY:{'$param':'stadium_page'}})
    adapted['id'] += '_by_page'
    adapted['label'] += ' (by article)'
    adapted['description'] = adapted['description'].replace('a stadium name','a verified stadium article path')
    adapted['schema_dependencies'] += [LINKED, KEY]
    return adapted
