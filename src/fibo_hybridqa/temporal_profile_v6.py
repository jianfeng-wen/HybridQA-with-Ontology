"""Shared prompt profile and structural temporal audit; no domain fact injection."""
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

PROFILE_PATH = Path(__file__).resolve().parents[2]/'prompts'/'temporal_profile_v6.md'
PROFILE = PROFILE_PATH.read_text(encoding='utf-8')
STAGES = {
    'requirements': 'Set temporal=true for needs involving dated attributes, decisions, versions, validity or source-relative status. Name distinct business time roles and entity/fact grain without asserting instance dates or currentness.',
    'draft': 'Reuse immutable TimeCore_ value types. Intrinsic time roles may belong directly to business entities; scoped/versioned facts belong to records with participants. Domain role predicates use temporal_role:<snake_case_role> and a foundation position/interval range. Keep decision, planned/actual occurrence and validity separate. Simple record validity/status can use the inherited interface. Missing dates never establish currentness or boundaries.',
    'build': 'Follow temporal_construction_plan compiled from CURRENT S. Choose one route per fact: prefer a semantically matching named time-role predicate; use inherited validAt/validDuring only as validity fallback, never duplicate the same assertion. Named roles use target rawText and NO record timeText. timeText is only for inherited validity. Explicit ranges such as 2004–2008 provide two stated year boundaries: create TemporalInterval, beginning/end TemporalPositions with rawText=2004/2008, normalizedValue=2004/2008, precision=year; this is extraction, not invention. Keep non-contiguous intervals separate. Never add an unstated month/day, infer endpoints from a duration, or leave a combined range as an orphan TemporalPosition. Preserve owner, participant and edge evidence. Point normalization is YYYY/YYYY-MM/YYYY-MM-DD/ISO datetime with precision=year/month/day/datetime. modifier=NONE/START/MID/END/APPROX/BEFORE/AFTER; status=current_at_source/historical_at_source/future_at_source/unknown. A missing boundary stays unknown.',
    'compose': 'Implement the reviewed temporal scope over actual G records. Source-relative status and name/role categories are independent. Preserve all-period requests and uncertain boundaries. Use supported equality/membership operators; unsupported interval comparison requires an explicit limitation, not raw-text sorting.',
    'repair': 'Preserve class grain, time roles, precision, source-relative status, participants and connections. Do not infer currentness from missing ends or chronology, fabricate boundaries, or discard historical versions.',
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
