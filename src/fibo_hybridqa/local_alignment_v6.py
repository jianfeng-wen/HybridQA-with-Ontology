"""Source-scoped correspondences for two views. Never assert OWL identity or copy facts."""
from collections import defaultdict
import re

from rapidfuzz.fuzz import ratio

from .graph_identity_v6 import exact_reference


def unique_choice(label, labels, threshold, margin):
    """Top label must be unambiguous and clear both absolute and relative thresholds."""
    query = exact_reference(label)
    if not query:
        return None
    ranked = sorted(((ratio(query,exact_reference(v)),k) for k,v in labels.items()),
                    key=lambda x:x[0], reverse=True)
    if not ranked or ranked[0][0] < threshold:
        return None
    if len(ranked)>1 and (ranked[0][0]==ranked[1][0] or ranked[0][0]-ranked[1][0]<margin):
        return None
    return ranked[0][1]


def _anchors(nodes, cells, pages, use_pages):
    result = defaultdict(set)
    for eid, node in nodes.items():
        for ev in node['evidence']:
            address, quote = ev['source_id'], ev['quote']
            if not quote.strip():
                continue
            cell = cells.get(address)
            if cell and exact_reference(quote)==exact_reference(cell['raw_text']):
                result[eid].add(address)
            page = pages.get(address)
            if not use_pages or not page or quote not in page['text']:
                continue
            name = exact_reference(node['label'])
            if not name or not re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',exact_reference(quote)):
                continue
            for cid in page.get('linked_cells', []):
                if cid in cells and cells[cid]['links']==[page['wiki_id']]:
                    result[eid].add(cid)
    return result


def _reciprocal(left, right):
    """Never resolve ties by row order; abstain if either endpoint is ambiguous."""
    by_cell = defaultdict(set)
    for node, keys in right.items():
        for cid in keys:
            by_cell[cid].add(node)
    reverse = defaultdict(set)
    for node, keys in left.items():
        for cid in keys:
            reverse[cid].add(node)
    pairs = {}
    for a, keys in left.items():
        if len(keys)!=1:
            continue
        cid, = keys
        if len(by_cell[cid])==len(reverse[cid])==1:
            b, = by_cell[cid]
            if len(right[b])==1:
                pairs[a] = {'target':b, 'cell':cid}
    return pairs


def align(source, original, view, source_type, target_type, header, *, method, role=None):
    """Original and view must be projections of the same physical source; keys are local IDs."""
    for graph in (original,view):
        if graph.get('context_id') != source['context_id']:
            raise ValueError('Refuse cross-context identity')
    left = {e['id']:e for e in original['entities'] if e['class_id']==source_type}
    right = {e['id']:e for e in view['entities'] if e['class_id']==target_type}
    if method in ('label','fuzzy'):
        names = {k:v['label'] for k,v in right.items()}
        threshold = 100 if method=='label' else 80
        return {a:{'target':b} for a,e in left.items()
                if (b:=unique_choice(e['label'],names,threshold,0)) is not None}
    if method not in ('cell','page','checked'):
        raise ValueError('Unknown alignment method')
    table = source['table']
    headers = [c for c in table['cells'] if c['row'] in table['header_rows']
               and exact_reference(c['raw_text'])==exact_reference(header)]
    layout = table['cells']
    if (len(headers)!=1 or len(table['header_rows'])!=1
            or len({(c['row'],c['column']) for c in layout})!=len(layout)
            or len({c['id'] for c in layout})!=len(layout)):
        return {}
    cells = {c['id']:c for c in table['cells']
             if c['row'] not in table['header_rows'] and c['column']==headers[0]['column']
             and c['raw_text'].strip() and len(c['links'])<=1}
    pages = {p['id']:p for p in source['paragraphs'] if p.get('kind')=='linked_passage'}
    if len(pages)!=sum(p.get('kind')=='linked_passage' for p in source['paragraphs']):
        return {}
    pairs = _reciprocal(_anchors(left,cells,pages,method!='cell'),
                        _anchors(right,cells,pages,method!='cell'))
    if method!='checked':
        return pairs
    if not role:
        raise ValueError('Checked alignment requires an object-side role')
    witnesses = defaultdict(list)
    for fact in original['object_facts']:
        if fact['predicate']!=role:
            continue
        for ref in fact['evidence']:
            cid = ref['source_id']
            if cid in cells and exact_reference(ref['quote'])==exact_reference(cells[cid]['raw_text']):
                witnesses[cid].append(fact)
    for a, pair in list(pairs.items()):
        proof = witnesses[pair['cell']]
        if not proof or {f['object'] for f in proof}!={a}:
            del pairs[a]
        else:
            pair['role_facts'] = sorted({f['id'] for f in proof})
    return pairs
