"""Read-only extraction proposals from Schema evidence. Never infer an instance from a hint."""
from collections import defaultdict
import re

from .graph_identity_v6 import exact_reference


def season_span(label):
    """Only consecutive years, in a caller-verified season column. These are labels, not dates."""
    match = re.fullmatch(r'([1-9]\d{3})\s*[/–—-]\s*(\d{2}|\d{4})', label.strip())
    if not match:
        return None
    year, suffix = match.groups()
    end = int(year) + 1
    if end > 9999 or str(end)[-len(suffix):] != suffix:
        return None
    return {'label':label, 'start_year':int(year), 'end_year':end}


def _valid_ref(ref, text):
    quote = ' '.join(ref['quote'].split())
    return bool(quote) and quote in ' '.join(text.split())


def schema_plans(schema, source):
    """Match complete single-hop keys before consulting G. No property IDs or domain vocabulary."""
    table = source['table']
    cells = {c['id']:c for c in table['cells']}
    headers = defaultdict(list)
    for c in cells.values():
        if c['row'] in table['header_rows']:
            headers[c['column']].append(c)
    labels = defaultdict(list)
    for col, group in headers.items():
        if len(group) == 1 and group[0]['raw_text'].strip():
            labels[exact_reference(group[0]['raw_text'])].append(col)
    unique = {idx[0] for idx in labels.values() if len(idx)==1}
    props = {p['id']:p for k in ('data_properties','object_properties') for p in schema.get(k, [])}
    mapped = defaultdict(dict)
    for pid, prop in props.items():
        candidates = defaultdict(set)
        for ref in prop.get('evidence', []):
            cid = ref['source_id']
            if cid in cells:
                cell = cells[cid]
                if _valid_ref(ref, cell['raw_text']) and cell['column'] in unique:
                    candidates[cell['column']].add(source['context_id'])
            elif re.search(r':cell:0:\d+$', cid) and not cid.startswith(source['context_id'] + ':'):
                # The fixed HybridQA selection uses row 0 as header. Never copy historical values.
                for col in labels.get(exact_reference(ref['quote']), []):
                    if col in unique:
                        candidates[col].add(cid.rsplit(':cell:', 1)[0])
        if len(candidates)==1:
            col, basis = next(iter(candidates.items()))
            mapped[prop['domain']][pid] = {'predicate':pid, 'column':col, 'origin_tables':sorted(basis)}
    plans = []
    for cls in schema.get('classes', []):
        paths = cls.get('primary_key') or []
        if not paths or any(len(path)!=1 for path in paths):
            continue
        fields = mapped[cls['id']]
        keys = [p[0] for p in paths]
        if len(fields)<2 or not set(keys) <= fields.keys():
            continue
        if not any(props[k].get('range') for k in fields):
            continue
        columns = [v['column'] for v in fields.values()]
        if len(set(columns)) != len(columns):
            continue
        shared = set.intersection(*(set(v['origin_tables']) for v in fields.values()))
        plans.append({'association':cls['id'], 'keys':keys, 'fields':list(fields.values()),
                      'shared_origins':sorted(shared),
                      'status':'candidate' if shared else 'review_mixed_origins'})
    return plans


def _page_topic(entities, anchors, cells, page):
    """Require a reciprocal link, an exact lead label and an evidence anchor. Abstain on ties."""
    if not anchors:
        return set()
    lead = exact_reference(page['text'])
    matches = set()
    for entity in entities:
        label = exact_reference(entity['label'])
        if not label or not re.match(re.escape(label)+r'(?!\w)', lead):
            continue
        for ev in entity['evidence']:
            cid = ev['source_id']
            if (cid in anchors and _valid_ref(ev,cells[cid]['raw_text'])) or (
                    cid==page['id'] and _valid_ref(ev,page['text']) and label in exact_reference(ev['quote'])):
                matches.add(entity['id'])
    return matches


def passage_obligations(schema, source, graph):
    """Separate page topic, relation direction, and citation coverage. None implies entailment."""
    cells = {c['id']:c for c in source['table']['cells'] if c['row'] not in source['table']['header_rows']}
    pages = {p['id']:p for p in source['paragraphs'] if p.get('kind')=='linked_passage'}
    nodes = {e['id']:e for e in graph['entities']}
    claims = []
    for prop in schema.get('object_properties', []):
        for ref in prop.get('evidence', []):
            page = pages.get(ref['source_id'])
            if not page or not _valid_ref(ref, page['text']):
                continue
            anchors = {cid for cid in page.get('linked_cells', []) if cid in cells and
                       cells[cid]['links'] == [page['wiki_id']]}
            topics = _page_topic(graph['entities'], anchors, cells, page)
            item = {'predicate':prop['id'], 'passage':page['id'], 'cells':sorted(anchors),
                    'topics':sorted(topics), 'quote':ref['quote']}
            if len(topics)!=1:
                item['status'] = 'ambiguous' if topics else 'verify_topic'
            else:
                topic, = topics
                role = [k for k, side in [('subject','domain'),('object','range')]
                        if nodes[topic]['class_id']==prop[side]]
                if len(role)!=1:
                    item['status'] = 'verify_path' if not role else 'verify_direction'
                else:
                    side, = role
                    matches = [f['id'] for f in graph['object_facts'] if f[side]==topic
                               and f['predicate']==prop['id'] and any(ev['source_id']==page['id']
                               and _valid_ref(ev,page['text']) and _valid_ref(ref,ev['quote'])
                               for ev in f['evidence'])]
                    item.update(status='cited' if matches else 'review_statement', side=side, fact_ids=matches)
            claims.append(item)
    return claims
