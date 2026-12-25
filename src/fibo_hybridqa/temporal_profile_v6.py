"""Shared prompt profile and structural temporal audit; no domain fact injection."""
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

PROFILE_PATH = Path(__file__).resolve().parents[2]/'prompts'/'temporal_profile_v6.md'
PROFILE = PROFILE_PATH.read_text(encoding='utf-8')
STAGES = {
    'requirements': 'Specify temporal/relationship requirements from the whole corpus; do not assert instance dates or currentness in R.',
    'draft': 'When temporal qualifications occur, declare reusable temporal types/properties and qualified records that preserve them. Cite original time expressions. Do not impose unique currentness or exact bounds without evidence.',
    'build': 'Instantiate only CURRENT S. Extract time expressions AND bind them to the correct fact/relationship record, including current/historical claims. Read all clauses, including former names and bounded periods. TemporalPosition/TemporalInterval nodes must qualify a supported fact through actual Schema paths; do not produce a standalone inventory of every date mention. If S has no path linking an event to its time, report that missing path instead of emitting orphan temporal nodes. Emit each assertion once: do not repeatedly create the same time expression or record under new IDs. Reuse a temporal position only when value, precision, modifier and source context agree; preserve genuinely distinct event scopes. Return a complete graph with relationships and literal facts, not an expanding entity list. If S lacks a compatible field/class, report the Schema gap instead of inventing fields. Before finishing, check that temporal clauses expressible in S have not been dropped.',
    'compose': 'Read time qualifiers already in G and the reviewed task scope, including source-supported implicit temporal constraints. Filter the actual record status when required, not merely a name category. Different statuses do not automatically imply a current-only request. Do not require article aliases to have been valid in a table season unless that is the query scope. If precision/reference time prevents comparison, retain qualified candidates or declare unsupported. Use only existing operators; this profile does not create a hidden temporal comparison operator.',
    'repair': 'Preserve precision, source-relative status and relationship bindings. Do not repair ambiguity by guessing boundaries, equating missing end with currentness, or dropping historical facts.',
}


def guidance(stage):
    return '\n\n'+PROFILE+'\nStage instruction: '+STAGES[stage] if stage in STAGES else ''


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
