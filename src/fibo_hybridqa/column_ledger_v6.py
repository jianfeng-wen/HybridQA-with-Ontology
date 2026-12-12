"""Column ledger: does the Schema give every table column a home?

The patch prompt is supposed to abstract each header into a class identity, a
data property or an object property. This module checks that after the fact:

- ``identity``        the column carries the row entity's declared key/name
- ``data_property``   the column is a literal attribute (one value per row)
- ``object_property`` the column points at another entity
- ``ambiguous``       both kinds match, so the abstraction is unclear
- ``unclassified``    no Schema element matches the header at all

Only strong matches count: a normalized header of at least three characters must
appear inside the property id or label, or at least two tokens must overlap.
That keeps a header like "From" from matching an unrelated
``mountainRangeDirection`` just because a label mentions "from".
"""
from collections import Counter
from dataclasses import dataclass, field

from .extraction_coverage_v6 import table_view, _tokens


STOPWORDS = {
    # relational or structural words that can appear in any label and therefore
    # cannot by themselves prove that a column was abstracted
    'from', 'to', 'into', 'with', 'and', 'the', 'for', 'by', 'of', 'in', 'on',
    'at', 'as', 'per', 'via', 'vs', 'than', 'this', 'that', 'its', 'his', 'her',
}


def _norm(text):
    import re
    return re.sub(r'[^a-z0-9]+', '', str(text).lower())


def _id_tokens(prop):
    return {token for token in _tokens(prop['id'] + ' ' + str(prop.get('label', '')))
            if token not in STOPWORDS and len(token) >= 3}


def _stem(token):
    """Drop a plural s so "winners" matches "winner" and "years" matches "year"."""
    return token[:-1] if len(token) > 4 and token.endswith('s') and not token.endswith('ss') else token


def _lexically_related(left, right):
    """Equal stems, or a shared prefix of at least four characters.

    The prefix rule keeps derivation pairs together ("qualified" vs
    "qualification") without merging unrelated short words.
    """
    if left == right:
        return True
    shorter = min(len(left), len(right))
    return shorter >= 4 and left[:4] == right[:4]


def _strong(header_norm, tokens, prop):
    """Match whole word tokens on the property id/label, ignoring generic words.

    Substring matching is deliberately not used: a header like "Venue" would
    otherwise match "clubAnnualRevenue", and "Score" would match "topScorer".
    """
    meaningful = {_stem(token) for token in tokens if token not in STOPWORDS and len(token) >= 3}
    candidates = {_stem(token) for token in _id_tokens(prop)}
    return any(_lexically_related(left, right) for left in meaningful for right in candidates)


def identity_properties(schema):
    """Property ids used inside any declared class primary key."""
    return {pid for cls in schema.get('classes', [])
            for path in cls.get('primary_key', []) for pid in path}


@dataclass(frozen=True)
class ColumnEntry:
    header: str
    disposition: str
    matched: list = field(default_factory=list)
    kinds: dict = field(default_factory=dict)
    domains: dict = field(default_factory=dict)
    from_patch: list = field(default_factory=list)
    facts: object = None
    detail: str = ''


def ledger(schema, source, graph=None, base=None):
    """Classify every non-label table column against the Schema."""
    view = table_view(source)
    keys = identity_properties(schema)
    data_props = schema.get('data_properties', [])
    object_props = schema.get('object_properties', [])
    base_ids = {element['id'] for kind in ('data_properties', 'object_properties')
                for element in (base or {}).get(kind, [])}
    data_counts = Counter(fact['predicate'] for fact in (graph or {}).get('data_facts', []))
    edge_counts = Counter(fact['predicate'] for fact in (graph or {}).get('object_facts', []))
    entries = []
    for column, header in sorted(view['headers'].items()):
        if column == 0:
            continue
        tokens, header_norm = _tokens(header), _norm(header)
        data_hits = [p for p in data_props if _strong(header_norm, tokens, p)]
        object_hits = [p for p in object_props if _strong(header_norm, tokens, p)]
        key_hits = [p for p in data_hits if p['id'] in keys]
        kinds, domains, from_patch = {}, {}, []
        for prop in data_hits + object_hits:
            kind = 'object_property' if prop in object_hits else 'data_property'
            kinds[prop['id']] = kind
            domains[prop['id']] = prop.get('domain', '')
            if base is not None and prop['id'] not in base_ids:
                from_patch.append(prop['id'])
        matched = list(kinds)
        if key_hits:
            disposition = 'identity'
        elif data_hits and object_hits:
            disposition = 'ambiguous'
        elif object_hits:
            disposition = 'object_property'
        elif data_hits:
            disposition = 'data_property'
        else:
            disposition = 'unclassified'
        facts = (sum(data_counts.get(pid, 0) + edge_counts.get(pid, 0) for pid in matched)
                 if graph is not None else None)
        detail = ''
        if disposition == 'unclassified':
            detail = 'no Schema element matches this header; the column was never abstracted'
        elif matched and facts == 0:
            detail = 'classified, but the graph carries no fact for it'
        entries.append(ColumnEntry(header=str(header), disposition=disposition, matched=matched,
                                   kinds=kinds, domains=domains, from_patch=from_patch,
                                   facts=facts, detail=detail))
    return entries


def summarize(entries):
    counts = Counter(entry.disposition for entry in entries)
    unclassified = [entry.header for entry in entries if entry.disposition == 'unclassified']
    ambiguous = [entry.header for entry in entries if entry.disposition == 'ambiguous']
    empty = [entry.header for entry in entries
             if entry.facts == 0 and entry.disposition != 'unclassified']
    if unclassified:
        status = 'gap'          # the column has no Schema home at all
    elif ambiguous or empty:
        status = 'review'       # a home exists but the abstraction or the facts need a look
    else:
        status = 'complete'
    return {
        'columns': len(entries),
        'counts': dict(counts),
        'unclassified': unclassified,
        'ambiguous': ambiguous,
        'classified_without_facts': empty,
        'from_patch': sorted({pid for entry in entries for pid in entry.from_patch}),
        'status': status,
    }


def audit_columns(schema, source, graph=None, base=None):
    entries = ledger(schema, source, graph, base)
    return {'summary': summarize(entries), 'columns': [entry.__dict__ for entry in entries]}
