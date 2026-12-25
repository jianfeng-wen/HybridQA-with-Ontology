"""Shared prompt profile and structural temporal audit; no domain fact injection."""
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

PROFILE_PATH = Path(__file__).resolve().parents[2]/'prompts'/'temporal_profile_v6.md'
PROFILE = PROFILE_PATH.read_text(encoding='utf-8')
STAGES = {
    'requirements': 'Set temporal=true for needs involving valid dates, intervals or source-relative status. R defines required capabilities; keep time attached to the appropriate fact/relationship grain without asserting instance dates or currentness.',
    'draft': 'Time belongs to a qualified business record with participants. Reuse the supplied TimeCore_ interface rather than parallel classes. Preserve point/interval/status distinctions. Missing dates or observed rows do not establish unique currentness, exact boundaries or cardinality.',
    'build': 'Instantiate only CURRENT S. Use its TimeCore_ interface when present; retain legacy temporal predicates only when that is the supplied S. Connect every time position/interval to the qualified business fact it describes. Preserve raw text, normalized value, precision and modifier separately; do not invent a day for a month/year. Put current/historical claims on the business record as source-relative status, not a fabricated date. Missing end means unknown. Copy temporal raw text and timeText exactly and cite a span covering the ENTIRE stored phrase. Distinguish a table period from linked-article validity time. Report missing Schema paths and keep genuinely distinct scopes separate.',
    'compose': 'Implement the reviewed temporal scope over actual G records. Source-relative status and name/role categories are independent. Preserve all-period requests and uncertain boundaries. Use supported equality/membership operators; unsupported interval comparison requires an explicit limitation, not raw-text sorting.',
    'repair': 'Preserve time precision, source-relative status, participants and interval connections. Do not infer currentness from a missing end, fabricate boundaries or discard conflicting historical facts.',
}


def guidance(stage):
    return '\n\nTemporal contract: '+STAGES[stage] if stage in STAGES else ''


def audit(schema, graph):
    roles = {p['id']: re.sub(r'[^a-z0-9]+', '_', p.get('semantic_role', '').lower()).strip('_')
             for p in schema['data_properties']}
    values, errors = defaultdict(lambda: defaultdict(list)), []
    counts = Counter()
    for fact in graph['data_facts']:
        role = roles.get(fact['predicate'], '')
        if not role.startswith('temporal_'):
            continue
        counts[role] += 1
        values[fact['subject']][role].append(fact['value'])
        value = fact['value']
        if role == 'temporal_precision' and value not in ('year', 'month', 'day', 'datetime'):
            errors.append({'fact_id': fact['id'], 'error': 'Unknown temporal precision'})
        if role == 'temporal_modifier' and value not in ('NONE', 'START', 'MID', 'END', 'APPROX', 'BEFORE', 'AFTER'):
            errors.append({'fact_id': fact['id'], 'error': 'Unknown temporal modifier'})
        if role == 'temporal_status' and value not in ('current_at_source', 'historical_at_source', 'future_at_source', 'unknown'):
            errors.append({'fact_id': fact['id'], 'error': 'Unknown source-relative temporal status'})
    for entity_id, fields in values.items():
        precision = fields.get('temporal_precision', [])
        for value in fields.get('temporal_normalized_value', []):
            try:
                if not isinstance(value, str):
                    raise TypeError('Normalized temporal value must be a string')
                if re.fullmatch(r'\d{4}', value):
                    date(int(value), 1, 1)
                    expected = 'year'
                elif re.fullmatch(r'\d{4}-\d{2}', value):
                    year, month = map(int, value.split('-'))
                    date(year, month, 1)  # Validation only: no day is stored as a fact.
                    expected = 'month'
                elif re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                    date.fromisoformat(value)
                    expected = 'day'
                elif 'T' in value:
                    datetime.fromisoformat(value)
                    expected = 'datetime'
                else:
                    raise ValueError('Unsupported normalized form; retain unresolved raw text')
                if set(precision) != {expected}:
                    raise ValueError('Normalized value requires matching precision '+expected)
                if not fields.get('temporal_raw_text'):
                    raise ValueError('Normalized value requires original temporal text')
            except (ValueError, TypeError) as exc:
                errors.append({'entity_id': entity_id, 'error': str(exc)})
    return {'profile': 'unified-temporal-v1', 'fact_counts': dict(counts),
            'temporal_entity_count': len(values), 'errors': errors, 'passed': not errors,
            'semantics_verified': False, 'source_coverage_verified': False}
