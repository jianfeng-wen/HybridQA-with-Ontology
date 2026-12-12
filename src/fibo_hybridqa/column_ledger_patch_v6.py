"""Column-ledger contract for question-guided Schema patches.

The patch must say what happened to every table column. This module defines the
output record and validates it against the patched Schema, so a column that was
silently skipped becomes a hard error instead of an unanswerable question later.
"""
from collections import Counter
from typing import Literal

from pydantic import Field

from . import sequential_schema_v4 as s
from .event_scope_v6 import ScopedPatch
from .extraction_coverage_v6 import table_view


class ColumnDisposition(s.Strict):
    column: str
    disposition: Literal['identity', 'data_property', 'object_property', 'not_modeled']
    element_ids: list[str] = Field(default_factory=list)
    reason: str = ''
    cardinality: Literal['single', 'multi'] = 'single'
    role: str = ''
    addressable: str = ''


class ConstantDisposition(s.Strict):
    constant: str
    source: Literal['table_column', 'linked_text', 'unavailable']
    element_ids: list[str] = Field(default_factory=list)
    reason: str = ''


class LedgerPatch(ScopedPatch):
    column_ledger: list[ColumnDisposition] = Field(default_factory=list)
    constant_ledger: list[ConstantDisposition] = Field(default_factory=list)


DISPOSITIONS = ('identity', 'data_property', 'object_property', 'not_modeled')


def element_kinds(schema):
    kinds = {element['id']: kind for kind in ('classes', 'object_properties', 'data_properties')
             for element in schema.get(kind, [])}
    identity = {pid for cls in schema.get('classes', [])
                for path in cls.get('primary_key', []) for pid in path}
    return kinds, identity


def header_columns(source):
    """Headers of every non-empty column, in table order.

    Column 0 is not assumed to be a row label: competition tables use it for
    "Season" or "Rank", and the ledger must disposition it like any other column.
    A repeated header ("Runners-up" twice) stays a separate column occurrence.
    """
    view = table_view(source)
    return [(column, str(header)) for column, header in sorted(view['headers'].items())
            if str(header).strip()]


def validate_ledger(ledger, schema, source):
    """Check the ledger covers every column and cites real, kind-compatible ids.

    Columns are compared as a multiset of header names, because a table may repeat
    a header ("Runners-up" appears twice in some league tables); each occurrence
    still needs its own entry. Returns a record instead of raising so the caller
    can feed the errors back as patch feedback.
    """
    errors, warnings = [], []
    kinds, identity = element_kinds(schema)
    expected = Counter(header for _column, header in header_columns(source))
    declared = Counter()
    for entry in ledger:
        name = str(entry.get('column', '')).strip()
        declared[name] += 1
        disposition = entry.get('disposition')
        ids = list(entry.get('element_ids') or [])
        reason = str(entry.get('reason') or '').strip()
        if disposition not in DISPOSITIONS:
            errors.append(f'{name!r}: unknown disposition {disposition!r}')
            continue
        if disposition == 'not_modeled':
            if not reason:
                errors.append(f'{name!r}: not_modeled needs a reason')
            if ids:
                errors.append(f'{name!r}: not_modeled must not cite element ids')
        else:
            if not ids:
                errors.append(f'{name!r}: {disposition} needs at least one element id')
            for element in ids:
                if element not in kinds:
                    if element in {c['id'] for c in schema.get('classes', [])}:
                        errors.append(f'{name!r}: {element!r} is a class; object_property must '
                                      'cite the object property that links it')
                    else:
                        errors.append(f'{name!r}: unknown Schema element {element!r}')
                    continue
                if disposition == 'object_property' and kinds[element] != 'object_properties':
                    errors.append(f'{name!r}: {element!r} is not an object property')
                if disposition == 'data_property' and kinds[element] != 'data_properties':
                    errors.append(f'{name!r}: {element!r} is not a data property')
                if disposition == 'identity' and element not in identity:
                    errors.append(f'{name!r}: {element!r} is not part of a declared primary key')
    missing = list((expected - declared).elements())
    extra = list((declared - expected).elements())
    for header in missing:
        errors.append(f'column {header!r} has no ledger entry')
    for name in extra:
        if name in expected:
            errors.append(f'column {name!r} is dispositioned more often than it appears')
        else:
            errors.append(f'ledger names a column that is not in the table: {name!r}')
    errors += _cardinality_and_role_errors(ledger, source)
    return {'ok': not errors, 'errors': errors, 'warnings': warnings,
            'missing': missing, 'extra': extra,
            'counts': {state: sum(1 for item in ledger if item.get('disposition') == state)
                       for state in DISPOSITIONS}}


def _cardinality_and_role_errors(ledger, source):
    """Domain-free checks: multi-value columns must be addressable, roles distinct."""
    from .schema_invariants_v6 import cardinality, roles
    errors = []
    declared = {}
    for entry in ledger:
        declared.setdefault(str(entry.get('column', '')).strip(), []).append(entry)
    for row in cardinality(source):
        entries = declared.get(row.header) or []
        if not entries:
            continue
        for entry in entries:
            if row.cardinality == 'multi' and entry.get('cardinality') == 'single':
                errors.append(f'column {row.header!r}: {row.multi}/{row.rows} cells hold several '
                              f'values, so cardinality must be multi (example {row.example!r})')
            if entry.get('cardinality') == 'multi' and not str(entry.get('addressable') or '').strip():
                errors.append(f'column {row.header!r}: multi needs an addressable description')
    for group in roles(source):
        header_names = [str(item['header']) for item in _headers_for(source, group['columns'])]
        for name in dict.fromkeys(header_names):
            needed = header_names.count(name)
            candidates = declared.get(name) or []
            if len(candidates) < needed:
                continue  # column coverage is reported by the caller's checks
            labels = [str(entry.get('role') or '').strip() for entry in candidates[:needed]]
            if any(not label for label in labels):
                errors.append(f'role_distinction: column {name!r} appears {needed} times and needs '
                              f'a non-empty role on every occurrence')
            elif len(set(labels)) < len(labels):
                errors.append(f'role_distinction: repeated column {name!r} must have distinct '
                              f'roles, got {labels}')
    return errors


def _headers_for(source, columns):
    rows = {}
    for cell in source['table']['cells']:
        rows.setdefault(cell['row'], {})[cell['column']] = cell['raw_text']
    header_rows = set(source['table'].get('header_rows', []))
    headers = rows[min(header_rows)] if header_rows else {}
    return [{'column': column, 'header': str(headers.get(column, ''))} for column in columns]


def ledger_feedback(report):
    """One compact feedback block for a rejected patch attempt."""
    lines = list(report['errors'])[:20]
    if report['warnings']:
        lines += ['warning: ' + warning for warning in report['warnings'][:5]]
    return '\n'.join(lines)


def validate_constants(constant_ledger, schema, source, question):
    """Check the question-constant ledger against where the constants really occur.

    - a constant present in a table cell must be carried by a column;
    - a constant present only in the linked text must be carried by an element too;
    - a constant that occurs nowhere must be declared unavailable with a reason, and
      the pipeline should abstain instead of answering.
    """
    from .schema_invariants_v6 import constant_sources
    errors = []
    kinds, _identity = element_kinds(schema)
    expected = {str(item['value']).strip().lower(): item for item in constant_sources(source, question)}
    declared = {}
    for entry in constant_ledger:
        name = str(entry.get('constant', '')).strip()
        declared.setdefault(name.lower(), []).append(entry)
    for name, item in expected.items():
        entries = declared.get(name) or []
        if not entries:
            if item['status'] != 'absent':
                errors.append(f'constant {item["value"]!r} occurs in the '
                              f'{"table" if item["status"] == "table_cell" else "linked text"} '
                              f'but has no ledger entry')
            continue
        entry = entries[0]
        source_kind = entry.get('source')
        ids = list(entry.get('element_ids') or [])
        reason = str(entry.get('reason') or '').strip()
        if source_kind == 'unavailable':
            if not reason:
                errors.append(f'constant {name!r}: unavailable needs a reason')
            if item['status'] != 'absent':
                errors.append(f'constant {name!r} does occur in the corpus '
                              f'({item["status"]}), so it is not unavailable')
            continue
        if item['status'] == 'absent':
            errors.append(f'constant {name!r} does not occur in the table or linked text; '
                          'declare it unavailable')
            continue
        if item['status'] == 'table_cell' and source_kind == 'linked_text':
            errors.append(f'constant {name!r} occurs in the table; declare source table_column')
        if item['status'] == 'linked_text' and source_kind == 'table_column':
            errors.append(f'constant {name!r} only occurs in the linked text; declare source '
                          'linked_text and add the element that carries it')
        if not ids:
            errors.append(f'constant {name!r}: needs the Schema element ids that carry it')
        for element in ids:
            if element not in kinds:
                errors.append(f'constant {name!r}: unknown Schema element {element!r}')
    for name in declared:
        if name not in expected:
            # A model may split a phrase differently ("syunik province" vs "Syunik").
            # Accept it when the same text really occurs in the question.
            if name and name in str(question).lower():
                continue
            errors.append(f'constant ledger names a constant that is not in the question: {name!r}')
    return {'ok': not errors, 'errors': errors,
            'unavailable': [item['value'] for name, item in expected.items()
                            if (declared.get(name) or [{}])[0].get('source') == 'unavailable']}


def cross_check(ledger, schema, source, graph=None):
    """Compare the declared ledger with the deterministic column classifier.

    A definite model claim is not a disagreement just because the classifier sees
    several lexical candidates: the classifier cannot choose, the model must.
    Only two cases are hard disagreements: a claim the Schema cannot support at
    all, and a column declared unused while a candidate clearly exists.
    """
    from .column_ledger_v6 import ledger as classify
    classified = {entry.header: entry for entry in classify(schema, source, graph)}
    disagreements, notes = [], []
    declared = {str(entry['column']).strip(): entry for entry in ledger}
    for header, entry in classified.items():
        claim = declared.get(header)
        if claim is None:
            continue
        claimed = claim['disposition']
        actual = entry.disposition
        if claimed == 'not_modeled' and actual != 'unclassified':
            disagreements.append({'column': header, 'declared': claimed, 'observed': actual,
                                  'matched': entry.matched})
        elif claimed in ('identity', 'data_property', 'object_property') and actual == 'unclassified':
            disagreements.append({'column': header, 'declared': claimed, 'observed': actual,
                                  'matched': entry.matched})
        elif claimed != 'not_modeled' and actual == 'ambiguous':
            notes.append({'column': header, 'declared': claimed, 'candidates': entry.matched})
    return {'disagreements': disagreements, 'notes': notes,
            'agree': not disagreements}
