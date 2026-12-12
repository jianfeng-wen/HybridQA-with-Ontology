"""Deterministic extraction-coverage checks for a built instance graph.

Three questions are answered without any model call:

1. column coverage  — for every table column, is there a Schema data property that
   matches it, and did the Build step actually emit facts for it?
2. relation coverage — for every object property whose domain class exists in the
   graph, was at least one edge emitted (both endpoints present but no edge means
   the relation was dropped)?
3. need coverage    — for each required requirement need, does the graph contain
   at least one instance of the element it maps to?

The checks only locate gaps; they do not decide semantic correctness. A "fail"
verdict means the graph is provably missing something the table or the question
needs, and the gap list is meant to be fed back as patch/build feedback.
"""
from collections import Counter
from dataclasses import dataclass, field

from .schema_coverage_gate_v6 import instance_counts


@dataclass(frozen=True)
class ColumnCheck:
    header: str
    candidates: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    status: str = 'unknown'          # covered | no_property | property_without_facts
    detail: str = ''


@dataclass(frozen=True)
class RelationCheck:
    property_id: str
    domain: str = ''
    range: str = ''
    facts: int = 0
    domain_entities: int = 0
    range_entities: int = 0
    status: str = 'unknown'          # covered | dropped_edge | range_absent


def _tokens(text):
    """Lower-case word tokens, splitting camelCase and snake_case.

    Header cells are prose ("Home ground", "Fee ( £ )") while Schema ids are
    camelCase ("homeGroundClub", "transferFeePounds"), so splitting both sides is
    required before the overlap test.
    """
    import re
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(text))
    return {token for token in re.split(r'[^a-z0-9]+', spaced.lower()) if len(token) >= 2}


def table_view(source):
    """Header labels by column plus the number of data rows."""
    rows = {}
    for cell in source['table']['cells']:
        rows.setdefault(cell['row'], {})[cell['column']] = cell['raw_text']
    header_rows = set(source['table'].get('header_rows', []))
    merged = {}
    for row in sorted(header_rows):
        merged.update(rows[row])
    data_rows = [row for row in sorted(rows) if row not in header_rows]
    return {'headers': merged, 'data_rows': len(data_rows)}


def column_checks(schema, source, graph):
    """Match each header to Schema data/object properties, then count emitted facts.

    A header is a candidate for a data property (literal column) or an object
    property (the column names a linked entity). Relation-shaped columns are
    reported separately so they do not duplicate the relation-coverage checks.
    """
    view = table_view(source)
    data_counts = Counter(fact['predicate'] for fact in graph.get('data_facts', []))
    edge_counts = Counter(fact['predicate'] for fact in graph.get('object_facts', []))
    data_properties = schema.get('data_properties', [])
    object_properties = schema.get('object_properties', [])
    checks = []
    for column, header in sorted(view['headers'].items()):
        if column == 0:
            continue  # row label column: identity is carried by entity.label
        tokens = _tokens(header)
        if not tokens:
            checks.append(ColumnCheck(header=str(header), status='no_property',
                                      detail='header has no comparable token'))
            continue
        data_candidates = [prop['id'] for prop in data_properties
                           if tokens & _tokens(prop['id'] + ' ' + str(prop.get('label', '')))]
        object_candidates = [prop['id'] for prop in object_properties
                             if tokens & _tokens(prop['id'] + ' ' + str(prop.get('label', '')))]
        data_facts = {candidate: data_counts.get(candidate, 0) for candidate in data_candidates}
        edge_facts = {candidate: edge_counts.get(candidate, 0) for candidate in object_candidates}
        if data_candidates and any(data_facts.values()):
            status, detail, facts = 'covered', '', data_facts
        elif object_candidates:
            status = 'relation_column'
            detail = 'header names a linked entity; edge coverage is checked by relation_checks'
            facts = edge_facts
        elif data_candidates:
            status, detail, facts = 'property_without_facts', \
                'candidate properties exist but carry no fact', data_facts
        else:
            status, detail, facts = 'no_property', 'no Schema property matches this header', {}
        checks.append(ColumnCheck(header=str(header), candidates=data_candidates + object_candidates,
                                  facts=facts, status=status, detail=detail))
    return checks


def relation_checks(schema, graph):
    """Flag object properties whose two endpoint classes exist but that carry no edge."""
    entities = graph.get('entities', [])
    class_counts = Counter(entity['class_id'] for entity in entities)
    edge_counts = Counter(fact['predicate'] for fact in graph.get('object_facts', []))
    checks = []
    for prop in schema.get('object_properties', []):
        domain, target = prop.get('domain', ''), prop.get('range', '')
        domain_entities = class_counts.get(domain, 0)
        range_entities = class_counts.get(target, 0)
        facts = edge_counts.get(prop['id'], 0)
        if facts:
            status = 'covered'
        elif domain_entities and range_entities:
            status = 'dropped_edge'
        elif domain_entities and not range_entities:
            status = 'range_absent'
        else:
            status = 'inapplicable'
        checks.append(RelationCheck(property_id=prop['id'], domain=domain, range=target,
                                    facts=facts, domain_entities=domain_entities,
                                    range_entities=range_entities, status=status))
    return checks


def need_checks(decision, schema, graph):
    """Required needs whose mapped elements have no instance in this graph."""
    gaps = []
    for check in decision.get('checks', []):
        if check.get('status') != 'covered' or not check.get('required'):
            continue
        counts = instance_counts(schema, graph, set(check.get('schema_ids') or []))
        if counts and not any(counts.values()):
            gaps.append({'requirement_id': check['requirement_id'],
                         'schema_ids': list(check.get('schema_ids') or []),
                         'instance_counts': counts})
    return gaps


ISSUE_KINDS = (
    # Most specific signal first: a wrong abstraction dominates, then facts the
    # build admits dropping, then a plain missing predicate.
    ('wrong_granularity', ('aggregate', 'granularity', 'per-season', 'season-level')),
    ('dropped_fact', ('omitted', 'dropped', 'not representable', 'cannot be represented')),
    ('missing_predicate', ('no schema property', 'no property', 'lacks', 'not modeled', 'no class')),
)


def classify_issues(graph):
    by_kind, samples = Counter(), []
    for issue in graph.get('issues', []) or []:
        text = str(issue).lower()
        kind = next((name for name, needles in ISSUE_KINDS
                     if any(needle in text for needle in needles)), 'other')
        by_kind[kind] += 1
        if len(samples) < 4:
            samples.append({'kind': kind, 'text': str(issue)[:200]})
    return {'count': len(graph.get('issues', []) or []), 'by_kind': dict(by_kind), 'samples': samples}


def verdict(columns, relations, needs, issues):
    """Fail only on provable gaps; warn on the self-reported ones."""
    reasons = []
    for check in columns:
        if check.status == 'property_without_facts':
            reasons.append(f'column {check.header!r}: property exists but no fact')
        elif check.status == 'no_property':
            reasons.append(f'column {check.header!r}: no matching Schema property')
    dropped = [check.property_id for check in relations if check.status == 'dropped_edge']
    if dropped:
        reasons.append('object properties with both endpoints but no edge: ' + ', '.join(dropped[:6]))
    if needs:
        reasons.append('required needs without instances: ' +
                       ', '.join(gap['requirement_id'] for gap in needs))
    if reasons:
        return 'fail', reasons
    if issues['by_kind'].get('wrong_granularity') or issues['by_kind'].get('missing_predicate') \
            or issues['by_kind'].get('dropped_fact'):
        return 'warn', [f"build issues report {issues['by_kind']}"]
    return 'pass', []


def audit(schema, source, graph, decision=None):
    """Full deterministic audit record for one question."""
    columns = column_checks(schema, source, graph)
    relations = relation_checks(schema, graph)
    needs = need_checks(decision, schema, graph) if decision else []
    issues = classify_issues(graph)
    level, reasons = verdict(columns, relations, needs, issues)
    return {
        'verdict': level,
        'reasons': reasons,
        'table': {**table_view(source),
                  'columns': [check.__dict__ for check in columns]},
        'relations': {
            'dropped_edge': [check.__dict__ for check in relations if check.status == 'dropped_edge'],
            'range_absent': [check.__dict__ for check in relations if check.status == 'range_absent'],
            'covered': sum(1 for check in relations if check.status == 'covered'),
            'inapplicable': sum(1 for check in relations if check.status == 'inapplicable')},
        'needs': needs,
        'issues': issues,
        'counts': {'entities': len(graph.get('entities', [])),
                   'object_facts': len(graph.get('object_facts', [])),
                   'data_facts': len(graph.get('data_facts', []))},
    }
