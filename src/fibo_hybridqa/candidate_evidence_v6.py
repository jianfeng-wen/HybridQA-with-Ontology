"""Isolated, source-preserving candidate diagnostics; no automatic answer selection."""
from collections import defaultdict, deque
from copy import deepcopy
import hashlib
import json
from urllib.parse import quote

from rdflib import Dataset, Graph, Literal, Namespace, RDF, URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from pyshacl import validate

EV = Namespace('urn:fibo:evidence:')


def canonical(text):
    return ' '.join(text.split()).casefold()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def address(value):
    return URIRef('urn:fibo:item:' + quote(value, safe=''))


def shortest_paths(graph, start_ids, candidate_ids, predicates):
    """Find directed paths in the actual graph, using the executed relation set."""
    edges = defaultdict(list)
    for fact in graph['object_facts']:
        if fact['predicate'] in predicates:
            edges[fact['subject']].append(fact)
    queue = deque((start, []) for start in sorted(set(start_ids)))
    visited = set(start_ids)
    result = {}
    while queue:
        node, path = queue.popleft()
        if node in candidate_ids:
            result[node] = path
        for fact in sorted(edges[node], key=lambda f: f['id']):
            target = fact['object']
            if target not in visited:
                visited.add(target)
                queue.append((target, path + [fact]))
    return result


def source_index(source):
    return {x['id']: x['raw_text'] for x in source['table']['cells']} | {
        x['id']: x['text'] for x in source['paragraphs']}


def source_link_warnings(source):
    """Exact duplicate body under different linked-cell labels is a review signal.

    This is NOT proof of contradiction or sameAs; aliases can also cause it.
    """
    cells = {c['id']: c for c in source['table']['cells']}
    groups = defaultdict(list)
    for paragraph in source['paragraphs']:
        if paragraph.get('kind') == 'linked_passage':
            groups[canonical(paragraph['text'])].append(paragraph)
    warnings = []
    for paragraphs in groups.values():
        if len(paragraphs) < 2:
            continue
        anchors = [cells[cid] for p in paragraphs for cid in p.get('linked_cells', []) if cid in cells]
        if len({canonical(c['raw_text']) for c in anchors}) < 2:
            continue
        warnings.append({'code': 'DUPLICATE_PASSAGE_DIFFERENT_ANCHORS',
            'source_ids': sorted(p['id'] for p in paragraphs),
            'anchors': [{'source_id': c['id'], 'text': c['raw_text']} for c in anchors],
            'body_sha256': fingerprint(canonical(paragraphs[0]['text'])),
            'severity': 'needs_source_identity_review',
            'proves_contradiction': False, 'automatically_merge_entities': False})
    return warnings


def candidate_packets(source, graph, start_ids, candidate_ids, predicates):
    entities = {e['id']: e for e in graph['entities']}
    paths = shortest_paths(graph, start_ids, set(candidate_ids), set(predicates))
    material = source_index(source)
    cells = {c['id']: c for c in source['table']['cells']}
    warnings = source_link_warnings(source)
    packets = []
    for candidate in sorted(set(candidate_ids)):
        path = paths.get(candidate)
        if path is None:
            packets.append({'candidate_id': candidate, 'label': entities[candidate]['label'],
                            'status': 'no_executed_graph_path', 'path': [], 'grounded': False})
            continue
        node_ids = {candidate} | {f[k] for f in path for k in ('subject', 'object')}
        facts = path + [f for f in graph['data_facts'] if f['subject'] in node_ids]
        evidence = [e for f in facts for e in f.get('evidence', [])]
        evidence += [e for nid in node_ids for e in entities[nid].get('evidence', [])]
        valid = all(f.get('evidence') for f in facts) and all(
            e['source_id'] in material and e['quote'].strip() and e['quote'] in material[e['source_id']]
            for e in evidence)
        cited = {e['source_id'] for e in evidence}
        rows = {cells[cid]['row'] for cid in cited if cid in cells}
        row_cells = [c for c in cells.values() if c['row'] in rows]
        row_ids = {c['id'] for c in row_cells}
        paragraphs = [p for p in source['paragraphs'] if p.get('kind') == 'linked_passage'
                      and (p['id'] in cited or row_ids.intersection(p.get('linked_cells', [])))]
        paragraph_ids = {p['id'] for p in paragraphs}
        packets.append({'candidate_id': candidate, 'label': entities[candidate]['label'],
            'status': 'source_backed_path' if valid else 'invalid_or_missing_source_evidence',
            'grounded': bool(valid), 'path': deepcopy(path), 'facts': deepcopy(facts),
            'table_rows': sorted(rows), 'cells': deepcopy(row_cells),
            'passages': deepcopy(paragraphs),
            'source_warnings': [deepcopy(w) for w in warnings if paragraph_ids.intersection(w['source_ids'])],
            'ranking_text': 'Candidate: ' + entities[candidate]['label'] + '\nTable:\n' +
                '\n'.join(' | '.join(c['raw_text'] for c in row_cells if c['row'] == row)
                          for row in sorted(rows)) + '\nLinked text:\n' +
                '\n'.join(dict.fromkeys(p['text'] for p in paragraphs))})
    return packets


def provenance_dataset(packets):
    """Business assertions live in per-source named graphs; metadata is separate."""
    dataset = Dataset()
    metadata = dataset.graph(DATASET_DEFAULT_GRAPH_ID)
    seen = set()
    for packet in packets:
        for fact in packet.get('facts', []):
            for evidence in fact.get('evidence', []):
                key = fingerprint([fact, evidence])
                if key in seen:
                    continue
                seen.add(key)
                assertion = URIRef('urn:fibo:assertion:' + key)
                source = address(evidence['source_id'])
                value = address(fact['object']) if 'object' in fact else Literal(fact['value'])
                dataset.graph(source).add((address(fact['subject']), address(fact['predicate']), value))
                for predicate, obj in [(RDF.type, EV.Assertion), (EV.source, source),
                        (EV.quote, Literal(evidence['quote'])), (EV.factId, Literal(fact['id']))]:
                    metadata.add((assertion, predicate, obj))
    return dataset


def validate_provenance(dataset):
    shape = Graph().parse(data='''
        @prefix sh: <http://www.w3.org/ns/shacl#> .
        @prefix ev: <urn:fibo:evidence:> .
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
        ev:AssertionShape a sh:NodeShape; sh:targetClass ev:Assertion;
          sh:property [sh:path ev:source; sh:minCount 1; sh:maxCount 1; sh:nodeKind sh:IRI];
          sh:property [sh:path ev:quote; sh:minCount 1; sh:datatype xsd:string; sh:minLength 1];
          sh:property [sh:path ev:factId; sh:minCount 1; sh:datatype xsd:string].
        ''', format='turtle')
    conforms, _, report = validate(dataset.graph(DATASET_DEFAULT_GRAPH_ID), shacl_graph=shape, inference='none')
    return {'conforms': bool(conforms), 'report': str(report),
            'purpose': 'Evidence record structure only; not a truth or uniqueness proof'}


def assess_candidates(packets):
    grounded = [p for p in packets if p['grounded']]
    warnings = [w for p in packets for w in p.get('source_warnings', [])]
    unique = {fingerprint(w): w for w in warnings}
    if not grounded:
        status = 'insufficient_evidence'
    elif len(grounded) > 1:
        status = 'ambiguous_multiple_source_backed_candidates'
    elif len(packets) > 1 or unique:
        status = 'needs_evidence_review'
    else:
        status = 'single_graph_candidate'
    return {'status': status, 'candidate_labels': [p['label'] for p in grounded],
            'source_warnings': list(unique.values()), 'selected_answer': None,
            'automatic_selection_enabled': False,
            'reason': 'Ranking scores are relevance signals, not proof that other supported candidates are false.'}


def rank_candidates(question, packets, encoder):
    documents = [p['ranking_text'] for p in packets]
    scores = list(encoder.rerank(question, documents))
    if len(scores) != len(packets):
        raise ValueError('Reranker did not return one score per candidate')
    return sorted([{'candidate_id': p['candidate_id'], 'label': p['label'],
                    'score': float(score)} for p, score in zip(packets, scores)],
                  key=lambda item: (-item['score'], item['candidate_id']))
