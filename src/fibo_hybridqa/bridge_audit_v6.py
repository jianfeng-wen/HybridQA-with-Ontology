"""Question- and label-blind structural diagnostics for HybridQA.

An anchor needs a reciprocal cell -> page link, a verbatim cell citation
and a verbatim passage fact sharing a graph endpoint. This is NOT entailment.
"""
from collections import Counter, defaultdict


def _norm(text):
    return ' '.join(text.split())


def bridge_audit(source, graph):
    cells = {c['id']: c for c in source['table']['cells']
             if c['row'] not in source['table']['header_rows']}
    pages = {p['id']: p for p in source['paragraphs'] if p.get('kind') == 'linked_passage'}
    text = {k: _norm(c['raw_text']) for k, c in cells.items()}
    text.update({k: _norm(p['text']) for k, p in pages.items()})
    nodes = {e['id'] for e in graph['entities']}
    anchors, facts = defaultdict(set), defaultdict(set)
    citations = defaultdict(list)
    invalid = []
    for kind in ('entities', 'data_facts', 'object_facts'):
        for record in graph[kind]:
            endpoints = ({record['id']} if kind == 'entities' else
                         {record['subject'], record.get('object')} & nodes)
            for ev in record.get('evidence', []):
                key = ev['source_id']
                if key not in text:
                    continue  # metadata, headers and derived references are outside this measure
                quote = _norm(ev.get('quote') or '')
                if not quote or quote not in text[key]:
                    invalid.append([record['id'], key])
                    continue
                if key in cells:
                    anchors[key].update(endpoints)
                elif kind != 'entities':
                    facts[key].update(endpoints)
                    citations[key].append({'id': record['id'], 'predicate': record['predicate'],
                                           'nodes': sorted(endpoints), 'quote': quote})

    pairs = []
    for pid, page in pages.items():
        for cid in sorted(set(page.get('linked_cells', [])) & cells.keys()):
            if page.get('wiki_id') not in cells[cid]['links']:
                continue
            common = anchors[cid] & facts[pid]
            pairs.append({'cell': cid, 'passage': pid,
                          'cell_nodes': sorted(anchors[cid]), 'shared_nodes': sorted(common),
                          'passage_facts': len(citations[pid]),
                          'status': ('no_passage_fact' if not citations[pid] else
                                     'no_cell_anchor' if not anchors[cid] else
                                     'disconnected' if not common else 'shared_endpoint')})
    return {'version': 1, 'context_id': source['context_id'],
            'linked_passages': len(pages), 'with_fact_citation': sum(bool(citations[p]) for p in pages),
            'pair_count': len(pairs), 'counts': dict(Counter(p['status'] for p in pairs)),
            'pairs': pairs, 'citations': dict(citations), 'unmatched_quotes': invalid}
