"""Closed-world diagnostics for the current source, separate from OWL consistency."""
from collections import Counter, defaultdict
from urllib.parse import quote

from rdflib import Graph, Literal, RDF, URIRef
from rdflib.namespace import SH

from .bridge_audit_v6 import bridge_audit
from .football_paths_v6 import row_paths


def column_candidates(schema, source):
    """Use exact normalized labels only. Multiple roles per column remain alternatives."""
    labels = defaultdict(list)
    for kind in ('data_properties', 'object_properties'):
        for prop in schema.get(kind, []):
            key = ' '.join(prop.get('label', '').casefold().split())
            if key:
                labels[key].append(prop['id'])
    if not labels:
        return []
    table = source['table']
    matches = []
    for cell in table['cells']:
        if cell['row'] not in table['header_rows']:
            continue
        key = ' '.join(cell['raw_text'].casefold().split())
        if key in labels:
            matches.append({'column':cell['column'], 'header_id':cell['id'],
                            'predicate_candidates':sorted(labels[key])})
    return matches


def role_conflicts(source, graph, candidates):
    """Flag a role used twice on the same row, once outside its matching header."""
    table = source['table']
    roles = defaultdict(set)
    for hint in candidates:
        for pid in hint['predicate_candidates']:
            roles[pid].add(hint['column'])
    cells = {c['id']: c for c in table['cells'] if c['row'] not in table['header_rows']}
    groups = defaultdict(list)
    for kind in ('data_facts', 'object_facts'):
        for fact in graph[kind]:
            pid = fact['predicate']
            if pid not in roles:
                continue
            # Do not guess which cell provides the value in a joint citation.
            refs = {ev['source_id'] for ev in fact.get('evidence', []) if ev['source_id'] in cells}
            if len(refs) == 1:
                cell = cells[refs.pop()]
                groups[(fact['subject'], pid, cell['row'])].append(cell)
    conflicts = []
    for (subject, pid, row), refs in sorted(groups.items()):
        matched = sorted({c['id'] for c in refs if c['column'] in roles[pid]})
        other = sorted({c['id'] for c in refs if c['column'] not in roles[pid]})
        if matched and other:
            conflicts.append({'subject':subject, 'predicate':pid, 'row':row,
                              'matching_cells':matched, 'other_cells':other})
    return conflicts


def iri(group, name):
    return URIRef('urn:hybridqa:' + group + ':' + quote(name, safe=''))


def validate_shapes(schema, graph):
    """Check declared cardinalities and value classes on every materialized instance."""
    from pyshacl import validate
    data, shapes = Graph(), Graph()
    instances = {iri('node', e['id']): e['id'] for e in graph['entities']}
    for e in graph['entities']:
        data.add((iri('node', e['id']), RDF.type, iri('class', e['class_id'])))
    for assertion in graph.get('class_assertions', []):
        data.add((iri('node', assertion['entity_id']), RDF.type, iri('class', assertion['class_id'])))
    for kind in ('data_facts', 'object_facts'):
        for fact in graph[kind]:
            target = iri('node', fact['object']) if kind == 'object_facts' else Literal(fact['value'])
            data.add((iri('node', fact['subject']), iri('property', fact['predicate']), target))
    ids = {}
    for c in schema.get('constraints', []):
        kind = c['kind']
        shape = iri('shape', c['id'])
        ids[shape] = c['id']
        shapes.add((shape, SH.targetClass, iri('class', c['class_id'])))
        if kind == 'disjoint_classes':
            shapes.add((shape, RDF.type, SH.NodeShape))
            forbidden = iri('forbidden', c['id'])
            shapes.add((shape, SH['not'], forbidden))
            shapes.add((forbidden, SH['class'], iri('class', c['other_class'])))
            continue
        shapes.add((shape, RDF.type, SH.PropertyShape))
        shapes.add((shape, SH.path, iri('property', c['property_id'])))
        if kind in ('min_cardinality', 'exact_cardinality'):
            shapes.add((shape, SH.minCount, Literal(c['count'])))
        if kind in ('max_cardinality', 'exact_cardinality'):
            shapes.add((shape, SH.maxCount, Literal(c['count'])))
        if kind == 'all_values_from':
            shapes.add((shape, SH['class'], iri('class', c['filler_class'])))
        if kind == 'some_values_from':
            filler = iri('filler', c['id'])
            shapes.add((shape, SH.qualifiedValueShape, filler))
            shapes.add((shape, SH.qualifiedMinCount, Literal(1)))
            shapes.add((filler, SH['class'], iri('class', c['filler_class'])))
    if not ids:
        return {'shape_count': 0, 'conforms': None, 'violations': []}
    conforms, report, _ = validate(data, shacl_graph=shapes, inference='none', inplace=False)
    if not isinstance(report, Graph):
        raise ValueError('SHACL validation could not run: ' + str(report)[:300])
    errors = []
    for r in report.subjects(RDF.type, SH.ValidationResult):
        focus = report.value(r, SH.focusNode)
        shape = report.value(r, SH.sourceShape)
        errors.append({'entity': instances.get(focus, str(focus)), 'constraint': ids.get(shape, str(shape)),
                       'component': str(report.value(r, SH.sourceConstraintComponent)).split('#')[-1]})
    return {'shape_count': len(ids), 'conforms': bool(conforms),
            'violations': sorted(errors, key=lambda e: (e['constraint'], e['entity'], e['component']))}


def evidence_witnesses(requirements, coverage, graph):
    """Join declared IDs to actual evidence. Alternative realizations need human review."""
    checks = {row['requirement_id']: row for row in coverage or []}
    by_element = {}
    for kind in ('entities', 'object_facts', 'data_facts'):
        for record in graph[kind]:
            key = record['class_id'] if kind == 'entities' else record['predicate']
            by_element.setdefault(key, []).append(record)
    witnesses = []
    for need in (requirements or {}).get('needs', []):
        if not need['required']:
            continue
        row = checks.get(need['id'], {})
        expected = need.get('evidence', [])
        matches = set()
        for element in row.get('schema_ids', []):
            for record in by_element.get(element, []):
                for actual in record.get('evidence', []):
                    quote = ' '.join(actual['quote'].split())
                    if quote and any(ref['source_id'] == actual['source_id']
                                     and ref['quote'].strip() and ' '.join(ref['quote'].split()) in quote
                                     for ref in expected):
                        matches.add(record['id'])
        status = ('unmapped' if row.get('status') != 'covered' else
                  'no_source_anchor' if not expected else 'matched' if matches else 'check_evidence')
        witnesses.append({'requirement_id': need['id'], 'status': status, 'matched': sorted(matches)})
    return witnesses


def coverage_record(schema, source, graph, coverage, requirements=None):
    """Identify gaps by physical column, requirement predicate and source address."""
    cited = {ev['source_id'] for kind in ('entities', 'object_facts', 'data_facts')
             for item in graph[kind] for ev in item.get('evidence', []) if ev.get('quote')}
    headers = set(source['table']['header_rows'])
    columns = {}
    for c in source['table']['cells']:
        column = columns.setdefault(str(c['column']), {'headers': [], 'nonempty': 0, 'uncited': []})
        if c['row'] in headers:
            column['headers'].append(c['raw_text'])
        elif c['raw_text'].strip():
            column['nonempty'] += 1
            if c['id'] not in cited:
                column['uncited'].append(c['id'])
    counts = Counter(f['predicate'] for k in ('object_facts', 'data_facts') for f in graph[k])
    properties = {p['id'] for k in ('object_properties', 'data_properties') for p in schema[k]}
    gaps = []
    for need in coverage or []:
        missing = sorted(pid for pid in properties.intersection(need['schema_ids']) if not counts[pid])
        if missing:
            gaps.append({'requirement': need['requirement_id'], 'absent_predicates': missing})
    bridges = bridge_audit(source, graph)
    validation = validate_shapes(schema, graph)
    entities = {e['id']: e for e in graph['entities']}
    # Build feedback is derived only from S, G and the original corpus.
    # Do not pass requirement IDs, Judge text, question, or training answers.
    recheck = {}
    paths = row_paths(schema, source, graph)
    gaps_by_row = [r['sources'] for r in paths if r['status'] == 'review']
    if gaps_by_row:
        recheck['row_path_cells'] = gaps_by_row[:12]
    unresolved = graph.get('football_review', {}).get('unresolved', [])
    if unresolved:
        recheck['check_role_sources'] = [item.get('passages') or [item['cell']] for item in unresolved[:12]]
    candidates = column_candidates(schema, source)
    conflicts = role_conflicts(source, graph, candidates)
    if conflicts:
        recheck['compare_column_roles'] = [
            {'predicate':c['predicate'], 'sources':c['matching_cells'] + c['other_cells']}
            for c in conflicts[:12]]
    uncited_cells = [v['uncited'][0] for v in columns.values() if v['uncited']]
    if uncited_cells:
        recheck['uncited_cell_examples'] = uncited_cells[:16]
    no_fact = [p['id'] for p in source['paragraphs'] if p.get('kind') == 'linked_passage'
               and not bridges['citations'][p['id']]]
    if no_fact:
        recheck['passages_without_fact_citations'] = no_fact[:16]
    for violation in validation['violations'][:12]:
        e = entities.get(violation['entity'], {})
        recheck.setdefault('constraint_examples', []).append({
            'constraint': violation['constraint'], 'component': violation['component'],
            'sources': [ref['source_id'] for ref in e.get('evidence', [])[:3]]})
    witnesses = evidence_witnesses(requirements, coverage, graph)
    focus = {'row_path_status':dict(Counter(r['status'] for r in paths)),
             'rows_to_review':[r for r in paths if r['status']=='review'][:12],
             'needs_review': [w['requirement_id'] for w in witnesses if w['status']!='matched'][:16],
             'predicate_gaps': gaps[:12], 'source_recheck': recheck,
             'uncited_columns': [{'column': k, 'headers': v['headers'], 'count': len(v['uncited']),
                                  'examples': v['uncited'][:2]} for k, v in columns.items() if v['uncited']],
             'link_status_counts': bridges['counts'], 'shape_failures': validation['violations'][:12],
             'interpretation': 'Diagnostics only. Check source support, scope and applicability before repair. '
                               'Never invent an entity or fact to satisfy a shape.'}
    return {'columns': columns, 'column_candidates': candidates, 'role_conflicts': conflicts, 'row_paths': paths,
            'requirement_witnesses': witnesses, 'predicate_gaps': gaps,
            'bridges': bridges, 'shacl': validation, 'focus': focus}
