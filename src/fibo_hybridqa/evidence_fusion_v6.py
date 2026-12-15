"""Experimental, source-local projections. No changes to adopted schemas or graphs."""
from collections import defaultdict
from copy import deepcopy
import re
from urllib.parse import unquote

from pyshacl import shacl_rules
from rdflib import Graph, Literal, Namespace, RDF, URIRef
from rdflib.namespace import PROV

from .domain_graph_v6 import validate_shapes
from .graph_bindings_v4 import binding_issues
from .graph_identity_v6 import canonicalize_fact_ids, normalize_graph_ids
from .graph_policy_v6 import enrich
from .hybridqa_data import page_key
from .physical_units_v6 import check_graph
from .sequential_schema_v4 import digest, source_material
from .spires_v6 import candidate_graph, compile_function

NS = Namespace('https://example.org/v6/fusion/')
# All conclusions are about a single occurrence, not a global owl:equivalentClass assertion.
RULES = """
@prefix f: <https://example.org/v6/fusion/> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
f:RoleShape a sh:NodeShape ; sh:targetNode f:batch ;
    sh:rule [ a sh:SPARQLRule ; sh:construct '''
      PREFIX f: <https://example.org/v6/fusion/>
      CONSTRUCT { ?c f:eligible f:ClubRole }
      WHERE {
        $this f:member ?c . ?c f:roleHeader ?h .
        { ?c f:linked ?p } UNION { ?c f:localAnchor ?a . ?a f:linked ?p }
        VALUES ?h { "club" "team" }
        ?p f:mentions ?type .
        VALUES ?type { f:Club f:FootballSection }
        FILTER NOT EXISTS { ?p f:mentions f:NationalTeam }
        FILTER NOT EXISTS { ?c f:linked ?other . FILTER (?p != ?other) }
      }
    ''' ] .
"""
CLUB = re.compile(r'\b(?:football|soccer|fotball|fotboll|futbol) club\b', re.I)
NATION = re.compile(r'\bnational (?:association )?(?:football|soccer) team\b|'
                    r'\brepresents? .{1,60} in (?:men .s )?international (?:football|soccer)', re.I)
VENUE = re.compile(r'\b(?:stadium|stadion|arena|football ground)\b', re.I)


def linked(cell, pages):
    if len(cell['links']) != 1:
        return None
    page = pages.get(cell['links'][0])
    if (page and page['kind'] == 'linked_passage' and page['wiki_id'] == cell['links'][0]
            and cell['id'] in page['linked_cells']):
        return page
    return None


def add_role(graph, cell, header, pages, expanded=False):
    c = URIRef(cell['id'])
    graph.add((NS.batch, NS.member, c))
    graph.add((c, NS.roleHeader, Literal(header.strip().casefold())))
    page = linked(cell, pages)
    if not page:
        return
    p = URIRef(page['id'])
    graph.add((c, NS.linked, p))
    lead = page['text'].split(' . ', 1)[0][:380]
    if expanded:
        intro = ' . '.join(page['text'].split(' . ')[:2])[:650]
        if (re.search(r'\bsports club\b', intro, re.I)
                and re.search(r'\b(?:football|soccer)\b', intro, re.I)):
            graph.add((p, NS.mentions, NS.FootballSection))
            graph.add((p, NS.quote, Literal(intro)))
        lead = intro
    for pattern, kind in [(CLUB, NS.Club), (NATION, NS.NationalTeam)]:
        match = pattern.search(lead)
        if match:
            graph.add((p, NS.mentions, kind))
            graph.add((p, NS.quote, Literal(match.group())))


def local_anchors(graph, entries):
    """Permit one hop to a unique linked label on the same article, never across seasons."""
    groups = defaultdict(list)
    for table, cell in entries:
        label = ' '.join(cell['raw_text'].casefold().split())
        if label:
            groups[page_key(table), label].append(cell)
    for group in groups.values():
        anchors = [c for c in group if c['links']]
        if len(anchors) != 1 or len(anchors[0]['links']) != 1:
            continue
        anchor = URIRef(anchors[0]['id'])
        if not graph.value(anchor, NS.linked):
            continue
        for cell in group:
            if not cell['links']:
                graph.add((URIRef(cell['id']), NS.localAnchor, anchor))


def eligible(graph):
    # Always rebuild conclusions from the evidence graph after a change.
    if any(graph.triples((None, NS.eligible, None))):
        raise ValueError('Expected evidence without derived permissions')
    inferred = shacl_rules(graph, shacl_graph=Graph().parse(data=RULES, format='turtle'),
                           inplace=False)
    return {str(s) for s in inferred.subjects(NS.eligible, NS.ClubRole)}


SEPARATOR = re.compile(r' (?:and|&|/|,|\|) |; ?', re.I)
KIT = re.compile(r'([^()]+?) \( (home|away|homeaway) kit \)', re.I)


def needs_review(cell):
    return len(cell['links']) > 1 or bool(SEPARATOR.search(cell['raw_text']) or KIT.search(cell['raw_text']))


def title(wiki):
    return unquote(wiki.rsplit('/', 1)[-1]).replace('_', ' ').casefold()


def segments(cell, role):
    """Return exact substring candidates and optional qualifiers. A list of links is not a list of values."""
    text = cell['raw_text']
    links = [title(w) for w in cell['links']]
    if not text.strip() or text.strip().casefold() in {'-', 'none', 'n/a', '?', '–', '—', 'unknown', 'tbc', 'tba'}:
        return []
    if role not in ('homeGround', 'teamShirtSponsor', 'teamCaptain'):
        raise ValueError('Unknown role')
    if not needs_review(cell) or links == [text.casefold()]:
        return [(text, None)]
    if role == 'homeGround':
        # A venue name followed by geographic qualifiers. A second venue must never be dropped.
        if ' , ' in text:
            name, tail = text.split(' , ', 1)
            if (VENUE.search(name) and not VENUE.search(tail)
                    and not any(VENUE.search(w) for w in links[1:])
                    and (not links or VENUE.search(links[0]))):
                return [(name, None)]
            return []
        # Adjacent venues often have no separator in tokenized HTML tables.
        parts = re.findall(r'(.+?\bStadium\b)(?: \( \d+ \))?(?: |$)', text, re.I)
        if len(parts) == len(links) > 1 and all(
                p.casefold() == w for p, w in zip(parts, links)):
            if re.sub(r' \( \d+ \)', '', text) == ' '.join(parts):
                return [(p, None) for p in parts]
        return []
    if role == 'teamCaptain':
        return []
    kits = list(KIT.finditer(text))
    if kits:
        if ' '.join(m.group().strip() for m in kits) != text:
            return []
        return [(m[1].strip(), m[2].casefold()) for m in kits]
    if re.fullmatch(r'[^,]+ , (?:Inc|Ltd|Corp)\.?|[A-Z] & [A-Z] Group', text, re.I):
        return [(text, None)]
    if ' & ' in text or '(' in text or ')' in text:
        return []
    parts = SEPARATOR.split(text)
    if len(parts) < 2 or not all(x.strip() for x in parts) or len(links) > len(parts):
        return []
    return [(p, None) for p in parts]


def relaxed(schema, role):
    """Counterfactual for one maximum only. Do not weaken unrelated cardinalities."""
    selected = [r for r in schema['constraints'] if r['kind'] == 'max_cardinality'
                and r['property_id'] == role and r['count'] == 1]
    if len(selected) != 1:
        raise ValueError('Expected one maximum of one')
    copy = deepcopy(schema)
    copy['constraints'] = [r for r in copy['constraints'] if r['id'] != selected[0]['id']]
    return copy


def row_graph(sc, fn, source, subject, target, role, fields, mentions):
    """Project exact mentions, then validate the union against the ORIGINAL source."""
    if (not mentions or subject['row'] != target['row'] or subject['row'] == 0
            or subject['column'] == target['column'] or len(subject['links']) > 1
            or not segments(subject, 'teamCaptain')
            or any(qualifier for _, qualifier in mentions)):
        raise ValueError('Expected one row and unqualified values')
    cells = {c['id']: c for c in source['table']['cells']}
    if cells.get(subject['id']) != subject or cells.get(target['id']) != target:
        raise ValueError('Mismatched source')
    if mentions != segments(target, role):
        raise ValueError('Stale or incomplete mentions')
    plan = compile_function(sc, fn)
    slots = {v: k for k, v in plan['mapping'].items()}
    key, name = fields
    if set(slots) != {key, name, role}:
        raise ValueError('Unexpected function projection')
    raw = dict(entities=[], object_facts=[], data_facts=[], issues=[])
    for text, _ in mentions:
        if not text.strip() or target['raw_text'].count(text) != 1:
            raise ValueError('Need an unambiguous source span')
        # The view strips links from *subspans*. A multi-link cell cannot certify a page per mention.
        view = dict(source, table=dict(source['table'], cells=[
            dict(target, raw_text=text, links=[]) if c['id'] == target['id'] else c
            for c in cells.values()]))
        bindings = {key: dict(source_id=subject['id'], quote=subject['raw_text']),
                    name: dict(source_id=target['id'], quote=text)}
        candidate = {slots[key]: subject['raw_text'], slots[role]: {slots[name]: text}}
        part = candidate_graph(sc, plan, view, bindings, candidate)
        for group in ('entities', 'object_facts', 'data_facts'):
            raw[group].extend(part[group])
    graph, audit = normalize_graph_ids(raw, sc, source['context_id'])
    if audit['quarantined_references'] or audit['schema_boundary_omissions']:
        raise ValueError('Projection lost references')
    canonicalize_fact_ids(graph, source['context_id'])
    graph = check_graph(graph, sc, source_material(source))
    if binding_issues(sc, graph) or len(graph['object_facts']) != len(mentions):
        raise ValueError('Projection lost distinct grounded objects')
    return graph


def violations(sc, graph):
    return validate_shapes(sc, enrich(sc, graph))['violations']


YEAR = r'\b(?:19|20)\d{2}\b'
SIZE = r'\b(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{3,5})\b'
# Event year or explicitly dated observation. Never infer validity between events.
EVENTS = [
    ('change', rf'\bcapacity was (?:reduced|increased) from {SIZE}(?: seats)? to '
               rf'(?P<size>{SIZE})(?: seats)? in (?:[A-Za-z]+ )?(?P<year>{YEAR})'),
    ('change', rf'\bIn (?P<year>{YEAR}) , the capacity of (?:the )?stadium '
               rf'(?:had been|was) (?:upgraded|increased|reduced) to (?P<size>{SIZE})'),
    ('reported', rf'\b(?:stadium|ground)\b[^.;]{{0,45}}?\bholds (?P<size>{SIZE})'
                 rf'(?: spectators| people)? in (?P<year>{YEAR})'),
]


def dated(text, baseline=False):
    hits = []
    for sentence in re.finditer(r'(?:(?! \. ).)+', text):
        fragment = sentence.group()
        if not re.search(r'\b(?:capacity|holds|seats)\b', fragment, re.I):
            continue
        if baseline:
            years = list(re.finditer(YEAR, fragment))
            for m in re.finditer(SIZE, fragment):
                if years and not re.fullmatch(YEAR, m[0]):
                    near = min(years, key=lambda y: abs(y.start() - m.start()))
                    hits.append(dict(value=int(m[0].replace(',', '')), year=int(near[0]),
                                     kind='near', quote=fragment, offset=sentence.start()))
            continue
        for kind, pattern in EVENTS:
            for m in re.finditer(pattern, fragment, re.I):
                if re.search(r'\b(?:stand|planned|proposed|would|not|could|expected)\b',
                             fragment[:m.end()], re.I):
                    continue
                if re.match(r'\s*[-–/]\s*\d', fragment[m.end():]):
                    continue
                hits.append(dict(value=int(m['size'].replace(',', '')), year=int(m['year']),
                                 kind=kind, quote=m[0], offset=sentence.start()+m.start()))
    return hits


def observe(graph, venue, source_id, kind, value, quote, offset, material, year=None, scope=None):
    """One immutable, provenance-bearing observation. A table year is a reporting context."""
    if (not quote or offset < 0 or material.get(source_id, '')[offset:offset+len(quote)] != quote
            or not any(int(n.replace(',', '')) == value for n in re.findall(SIZE, quote))):
        raise ValueError('Missing evidence for capacity')
    if kind == 'table':
        if not scope or year is None or not re.fullmatch(SIZE, quote) or offset or material[source_id] != quote:
            raise ValueError('Missing table scope or invalid value')
    elif kind == 'undated':
        if year is not None:
            raise ValueError('Undated text cannot answer a year query')
    elif dict(value=value, year=year, kind=kind, quote=quote, offset=offset) not in dated(material[source_id]):
        raise ValueError('No evidence for event year')
    node = NS['obs/' + digest([venue, source_id, kind, value, quote, offset, year, scope])]
    for pred, obj in [(RDF.type, NS.Capacity), (NS.venue, Literal(venue)), (NS.kind, Literal(kind)),
                      (PROV.wasDerivedFrom, URIRef(source_id)), (NS.amount, Literal(value)),
                      (NS.quote, Literal(quote)), (NS.offset, Literal(offset))]:
        graph.add((node, pred, obj))
    if year is not None:
        graph.add((node, NS.year, Literal(year)))
    if scope:
        graph.add((node, NS.scope, Literal(scope)))
    return node


def lookup(graph, venue, year, kind, scope=None):
    if kind not in ('table', 'reported', 'change') or (kind == 'table') != bool(scope):
        raise ValueError('Specify table scope or a dated text event')
    matches = {}
    for node in graph.subjects(NS.venue, Literal(venue)):
        if ((node, NS.year, Literal(year)) not in graph or (node, NS.kind, Literal(kind)) not in graph
                or (scope and (node, NS.scope, Literal(scope)) not in graph)):
            continue
        evidence = graph.value(node, PROV.wasDerivedFrom, any=False)
        amount = graph.value(node, NS.amount, any=False)
        if evidence and amount is not None:
            matches.setdefault(int(amount), []).append(str(evidence))
    return dict(status=('conflict' if len(matches)>1 else 'found' if matches else 'unknown'),
                value=next(iter(matches)) if len(matches)==1 else None, sources=matches)


def passage_candidates(graph, venue, source_id):
    """An unscoped number may be displayed with its passage, never used as a season answer."""
    results = []
    for node in graph.subjects(PROV.wasDerivedFrom, URIRef(source_id)):
        if ((node, NS.venue, Literal(venue)) in graph and (node, NS.kind, Literal('undated')) in graph
                and (node, NS.year, None) not in graph):
            results.append(dict(value=int(graph.value(node, NS.amount, any=False)),
                                quote=str(graph.value(node, NS.quote, any=False)),
                                offset=int(graph.value(node, NS.offset, any=False))))
    return sorted(results, key=lambda x: x['offset'])
