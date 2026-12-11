"""Conservative adapters around maintained ISO/date/quantity libraries."""
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
import re

import pycountry
from dateutil.parser import parse, isoparse
from quantulum3 import parser as quantities


def country_code(text):
    return _country_code(text) if isinstance(text,str) else None


@lru_cache(maxsize=1024)
def _country_code(text):
    if not isinstance(text, str):
        return None
    value = text.strip()
    if re.fullmatch(r'[A-Za-z.\s]{2,8}', value):
        code = re.sub(r'[.\s]', '', value)
        if len(code) in (2, 3):
            value = code
    try:
        return pycountry.countries.lookup(value).alpha_3
    except LookupError:
        return None  # No fuzzy country guess or historical-border inference.


def canonical_date(text):
    return _canonical_date(text) if isinstance(text,str) else None


@lru_cache(maxsize=2048)
def _canonical_date(text):
    if not isinstance(text, str):
        return None
    text = text.strip()
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
            return isoparse(text).date().isoformat()
        # A complete named-month date; never fill missing parts from today's date.
        if (re.fullmatch(r'\d{1,2}\s+[A-Za-z]+\s+\d{4}', text)
                or re.fullmatch(r'[A-Za-z]+\s+\d{1,2},?\s+\d{4}', text)):
            return parse(text, fuzzy=False, default=datetime(2000, 1, 1)).date().isoformat()
    except (ValueError, OverflowError):
        pass
    return None  # Ambiguous numeric dates and partial dates remain unresolved.


@lru_cache(maxsize=2048)
def quantity_mentions(text):
    rows = []
    for q in quantities.parse(text):
        if q.uncertainty is not None:
            continue
        number = re.search(r'[-+]?\d[\d,]*(?:\.\d+)?', q.surface)
        if not number:
            continue
        reported = Decimal(number.group().replace(',', ''))
        base = Decimal(str(q.value))
        if not reported:
            continue
        scale = base / reported
        if scale not in {Decimal(1), Decimal('.01'), Decimal(1000), Decimal(1000000), Decimal(1000000000)}:
            continue
        kind = q.unit.entity.name
        if kind == 'currency':
            # A bare dollar sign does not prove USD rather than another dollar.
            unit = '$' if re.match(r'^\$\s*', q.surface) else q.unit.currency_code
            if not unit:
                continue
        elif q.unit.name == 'percentage':
            kind, unit = 'percent', 'percent'
            base, scale = reported / 100, Decimal('.01')
        elif q.unit.name == 'dimensionless':
            kind, unit = 'scalar', 'scalar'
        else:
            continue  # Existing physical-unit validator remains authoritative.
        rows.append({'reported': str(reported), 'base': str(base), 'kind': kind,
                     'unit': unit, 'multiplier': str(scale), 'surface': q.surface,
                     'span': list(q.span), 'parser': 'quantulum3'})
    return rows


def evidenced_unit(fact, prop):
    """Only infer an unambiguous quantity whose numeric magnitude matches the fact."""
    value = Decimal(str(fact['value']))
    options = {}
    for evidence in fact['evidence']:
        for mention in quantity_mentions(evidence['quote']):
            if Decimal(mention['reported']) != value:
                continue
            kind = mention['kind']
            if kind == 'scalar':
                if ('count' not in prop.get('semantic_role', '').casefold()
                        and 'number of' not in prop.get('description', '').casefold()):
                    continue
                kind = 'count'
            key = (kind, mention['unit'], mention['multiplier'])
            options.setdefault(key, []).append(evidence)
    if len(options) != 1:
        role=(prop.get('semantic_role','')+' '+prop.get('description','')).casefold()
        count_like=any(word in role for word in
            ('population','count','number of','capacity','attendance'))
        if count_like:
            evidence=[]
            for item in fact['evidence']:
                for match in re.findall(r'[-+]?\d[\d,]*(?:\.\d+)?',item['quote']):
                    try:reported=Decimal(match.replace(',',''))
                    except InvalidOperation:continue
                    if reported==value:
                        evidence.append(item);break
            if evidence:
                return {'kind':'count','unit':'count','multiplier':'1',
                    'evidence':list({(e['source_id'],e['quote']):e for e in evidence}.values())}
        return None
    (kind, unit, multiplier), evidence = next(iter(options.items()))
    return {'kind': kind, 'unit': 'count' if kind == 'count' else unit,
            'multiplier': multiplier, 'evidence': list({(e['source_id'], e['quote']): e for e in evidence}.values())}


def ground_numeric_arguments(function, arguments, binding, question, schema):
    """Scale query magnitudes only when the function actually filters that quantity."""
    args = dict(arguments); changes = []
    fields = {}
    properties = {p['id']: p for p in schema['data_properties']}
    for step in function.get('steps', []):
        if step['operator'] != 'filter_numeric':
            continue
        for condition in step['arguments'].get('conditions', []):
            prop = properties.get(condition['field'], {})
            if prop.get('numeric_role') != 'quantity':
                continue
            for key in ('minimum', 'maximum', 'equals', 'not_equals'):
                ref = condition.get(key)
                if isinstance(ref, dict) and set(ref) == {'$param'}:
                    fields[ref['$param']] = prop
    for name, prop in fields.items():
        if name not in args:
            continue
        slot = binding.get('slots', {}).get(name, {})
        evidence = slot.get('evidence', '')
        if not evidence or evidence not in question:
            continue
        value = Decimal(str(args[name])); matched = []
        for mention in quantity_mentions(question):
            if (not (evidence in mention['surface'] or mention['surface'] in evidence) or value not in (Decimal(mention['reported']), Decimal(mention['base']))
                    or mention['kind'] not in ('currency', 'percent')):
                continue
            role = prop.get('semantic_role', '').casefold()
            if mention['kind'] == 'currency' and not any(w in role for w in ('financial', 'money', 'revenue', 'price', 'cost', 'amount')):
                continue
            matched.append(mention)
        bases = {m['base'] for m in matched}
        if len(bases) == 1:
            base = next(iter(bases))
            if Decimal(base) != value:
                args[name] = float(Decimal(base))
                changes.append({'parameter': name, 'original': arguments[name], 'base_value': base,
                                'evidence': matched[0]['surface'], 'parser': 'quantulum3'})
    return args, changes
