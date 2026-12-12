"""Domain-free Schema invariants for table questions.

Four invariants decide whether a Schema can even express the query a question
asks for, without naming any domain concept:

1. queryability - every table column has a Schema home (see column_ledger_v6);
2. addressability - a column whose cells hold several values must expose each
   value separately, otherwise a question cannot filter on one member;
3. role distinction - columns sharing a header (or an identical token set) are
   different roles and need different properties;
4. constant match - every constant in the question should appear in some cell,
   and the column that carries it must be addressable.

The detectors are deterministic and dataset independent: they read separators,
header multiplicity and question tokens, never football (or any other) words.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .extraction_coverage_v6 import table_view

GROUPED_NUMBER = re.compile(r'^[-+]?\d{1,3}(,\d{3})+(\.\d+)?$')
SEPARATORS = re.compile(r'(;|/|–|—|\s+and\s+|\s*&\s*|,(?!\d{3}\b))')
YEAR = re.compile(r'\b(1[6-9]\d{2}|20\d{2})\b')
ORDINAL = re.compile(r'\b\d{1,3}(?:st|nd|rd|th)\b', re.I)
NUMBER = re.compile(r'\b\d+(?:\.\d+)?(?:\s*(?:%|percent))?', re.I)
QUOTED = re.compile(r'["“]([^"”]{2,40})["”]')
MONTHS = ('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august',
          'september', 'october', 'november', 'december')


def split_values(text):
    """Split one cell into candidate values, keeping thousands-separated numbers whole."""
    value = str(text).strip()
    if not value:
        return []
    if GROUPED_NUMBER.match(value):
        return [value]
    parts = [part.strip() for part in SEPARATORS.split(value)]
    return [part for part in parts if part and part not in (',', 'and', '&')]


def rows_of(source):
    rows = {}
    for cell in source['table']['cells']:
        rows.setdefault(cell['row'], {})[cell['column']] = cell['raw_text']
    header_rows = set(source['table'].get('header_rows', []))
    return rows, header_rows, [row for row in sorted(rows) if row not in header_rows]


@dataclass(frozen=True)
class ColumnCardinality:
    column: int
    header: str
    rows: int
    multi: int
    ratio: float
    cardinality: str = 'single'          # single | multi
    example: str = ''
    parts: int = 0


def cardinality(source, threshold=0.5):
    """Flag columns whose cells mostly hold several values."""
    rows, header_rows, data_rows = rows_of(source)
    if not header_rows:
        return []
    headers = rows[min(header_rows)]
    results = []
    for column, header in sorted(headers.items()):
        if not str(header).strip():
            continue
        cells = [str(rows[row].get(column, '')) for row in data_rows]
        multi = [cell for cell in cells if len(split_values(cell)) >= 2]
        ratio = len(multi) / len(cells) if cells else 0.0
        example = multi[0] if multi else ''
        results.append(ColumnCardinality(
            column=column, header=str(header), rows=len(cells), multi=len(multi),
            ratio=round(ratio, 3), cardinality='multi' if cells and ratio >= threshold else 'single',
            example=str(example)[:80], parts=max((len(split_values(cell)) for cell in cells), default=0)))
    return results


def _header_key(header):
    return tuple(sorted(token for token in re.split(r'[^a-z0-9]+', str(header).lower()) if token))


def roles(source):
    """Detect columns that share a header, or whose headers are token-identical."""
    rows, header_rows, _data = rows_of(source)
    if not header_rows:
        return []
    headers = {column: str(header) for column, header in rows[min(header_rows)].items()
               if str(header).strip()}
    by_name = defaultdict(list)
    by_tokens = defaultdict(list)
    for column, header in headers.items():
        by_name[header.strip().lower()].append(column)
        by_tokens[_header_key(header)].append(column)
    groups, seen = [], set()
    for name, columns in by_name.items():
        if len(columns) > 1:
            groups.append({'kind': 'duplicate_header', 'header': headers[columns[0]],
                           'columns': sorted(columns)})
            seen.update(columns)
    for key, columns in by_tokens.items():
        if len(columns) > 1 and not set(columns) <= seen:
            groups.append({'kind': 'same_tokens', 'header': headers[columns[0]],
                           'columns': sorted(columns)})
            seen.update(columns)
    return groups


QUESTION_WORDS = {'what', 'which', 'who', 'whom', 'whose', 'where', 'when', 'why', 'how',
                  'is', 'are', 'was', 'were', 'do', 'does', 'did', 'the', 'a', 'an',
                  'in', 'on', 'at', 'of', 'for', 'to', 'from', 'by', 'with', 'and', 'or'}
PROPER_NOUN = re.compile(r'\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})*)\b')


def question_constants(question):
    """Constants a reader would use to filter rows: values, dates and named entities."""
    text = str(question)
    found, seen = [], set()

    def add(value, kind):
        token = (value.lower(), kind)
        if token in seen:
            return
        seen.add(token)
        found.append({'value': value, 'kind': kind})

    for match in YEAR.finditer(text):
        add(match.group(1), 'year')
    for match in ORDINAL.finditer(text):
        add(match.group(0), 'ordinal')
    for match in NUMBER.finditer(text):
        value = match.group(0).strip()
        tail = text[match.end():match.end() + 2].lower()
        if tail in ('st', 'nd', 'rd', 'th'):
            continue  # already captured as an ordinal such as "12th"
        if value.lower() in {item['value'].lower() for item in found}:
            continue
        if YEAR.fullmatch(value):
            continue
        add(value, 'number')
    for match in QUOTED.finditer(text):
        add(match.group(1).strip(), 'quote')
    lowered = text.lower()
    for month in MONTHS:
        if re.search(r'\b' + month + r'\b', lowered):
            add(month, 'month')
    for match in PROPER_NOUN.finditer(text):
        phrase = match.group(1).strip()
        words = phrase.split()
        if words[0].lower() in QUESTION_WORDS:
            continue
        if phrase.lower() in MONTHS:
            continue
        add(phrase, 'name')
    return found


def constant_columns(source, question):
    """For each question constant, the table columns whose cells contain it."""
    rows, header_rows, data_rows = rows_of(source)
    headers = rows[min(header_rows)] if header_rows else {}
    results = []
    for constant in question_constants(question):
        value = constant['value']
        lowered = value.lower()
        hits, multi_only = [], True
        for column, header in sorted(headers.items()):
            cells = [str(rows[row].get(column, '')) for row in data_rows]
            matched = [cell for cell in cells if lowered in cell.lower()]
            if not matched:
                continue
            hits.append({'column': column, 'header': str(header),
                         'cells': len(matched),
                         'multi_valued_cells': sum(1 for cell in matched if len(split_values(cell)) >= 2)})
            if any(len(split_values(cell)) < 2 for cell in matched):
                multi_only = False
        results.append({**constant, 'columns': hits,
                        'status': 'cell_match' if hits else 'absent',
                        'only_inside_multi_value_cell': bool(hits) and multi_only})
    return results


def constant_sources(source, question):
    """Where each question constant actually occurs: a table cell, linked text, or nowhere.

    A constant that only lives in the linked text still has to become a queryable
    Schema element; a constant that occurs nowhere means the corpus cannot answer the
    question, so the pipeline should abstain instead of spending turns.
    """
    rows, header_rows, data_rows = rows_of(source)
    headers = rows[min(header_rows)] if header_rows else {}
    passages = [(paragraph['id'], paragraph['text']) for paragraph in source['paragraphs']]
    results = []
    for constant in question_constants(question):
        needle = constant['value'].lower()
        columns, passage_ids = [], []
        for column, header in sorted(headers.items()):
            cells = [str(rows[row].get(column, '')) for row in data_rows]
            matched = [cell for cell in cells if needle in cell.lower()]
            if matched:
                columns.append({'column': column, 'header': str(header), 'cells': len(matched),
                                'multi_valued_cells': sum(1 for cell in matched
                                                          if len(split_values(cell)) >= 2)})
        for passage_id, text in passages:
            if needle in str(text).lower():
                passage_ids.append(passage_id)
        if columns:
            status = 'table_cell'
        elif passage_ids:
            status = 'linked_text'
        else:
            status = 'absent'
        results.append({**constant, 'columns': columns, 'passage_ids': passage_ids,
                        'status': status})
    return results


def invariants(schema, source, question, ledger=None):
    """Aggregate the four invariants into one audit record."""
    from .column_ledger_v6 import ledger as classify
    declared = defaultdict(list)
    for entry in ledger or []:
        declared[str(entry.get('column', '')).strip()].append(entry)
    columns = classify(schema, source)
    unclassified = [entry.header for entry in columns if entry.disposition == 'unclassified']
    cardinality_rows = cardinality(source)
    role_groups = roles(source)
    constants = constant_columns(source, question)
    violations = []
    for row in cardinality_rows:
        entries = declared.get(row.header) or []
        if not entries:
            continue
        if row.cardinality == 'multi' and all(entry.get('cardinality') == 'single' for entry in entries):
            violations.append({'invariant': 'addressability', 'column': row.header,
                               'detail': f'{row.multi}/{row.rows} cells hold several values '
                                         f'but the ledger says single',
                               'example': row.example})
    for group in role_groups:
        header_names = [_header(source, column) for column in group['columns']]
        for name in dict.fromkeys(header_names):
            needed = header_names.count(name)
            entries = declared.get(name) or []
            if len(entries) < needed:
                continue  # column coverage is reported below
            labels = [str(entry.get('role') or '').strip() for entry in entries[:needed]]
            if any(not label for label in labels) or len(set(labels)) < len(labels):
                violations.append({'invariant': 'role_distinction', 'column': name,
                                   'detail': f'{group["kind"]}: {needed} occurrences of {name!r} '
                                             f'need distinct non-empty roles, got {labels}'})
    for constant in constants:
        if constant['status'] != 'cell_match':
            continue
        if constant['only_inside_multi_value_cell']:
            violations.append({'invariant': 'addressability', 'constant': constant['value'],
                               'detail': 'the constant only appears inside a multi-value cell, '
                                         'so it cannot be filtered on'})
        for hit in constant['columns']:
            if not declared.get(hit['header']):
                violations.append({'invariant': 'queryability', 'constant': constant['value'],
                                   'column': hit['header'],
                                   'detail': 'the carrying column has no ledger entry'})
    for header in unclassified:
        violations.append({'invariant': 'queryability', 'column': header,
                           'detail': 'no Schema element matches this column'})
    return {'columns': len(columns), 'unclassified': unclassified,
            'cardinality': [row.__dict__ for row in cardinality_rows
                            if row.cardinality == 'multi'],
            'role_groups': role_groups, 'constants': constants,
            'violations': violations,
            'status': 'fail' if violations else 'pass'}


def _header(source, column):
    rows, header_rows, _data = rows_of(source)
    headers = rows[min(header_rows)] if header_rows else {}
    return str(headers.get(column, ''))

