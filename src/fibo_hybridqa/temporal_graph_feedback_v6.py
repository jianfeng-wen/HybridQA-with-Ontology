"""Schema-derived temporal routes and source-scoped repair suggestions; never edits G."""
import re

from . import sequential_schema_v4 as s
from . import temporal_foundation_v6 as t

VERSION = 'temporal-construction-v1'


def construction_plan(schema):
    if not t.active(schema):
        return {'version': VERSION, 'enabled': False, 'owners': []}
    owners = []
    for cls in schema['classes']:
        cid = cls['id']
        if cid.startswith(t.PREFIX):
            continue
        roles = [{'predicate': p['id'], 'meaning': p.get('description', p['semantic_role']),
                  'range': p['range']} for p in t.role_properties(schema).values()
                 if s.subclass(cid, p['domain'], schema)]
        inherited = s.subclass(cid, t.RECORD, schema)
        if roles or inherited:
            owners.append({'class_id': cid, 'named_roles': roles,
                'validity_fallback': {'point': t.AT, 'interval': t.DURING} if inherited else None,
                'rule': 'Choose the named role matching this fact. Use inherited validity only for '
                        'a separate genuine validity assertion or when no named role expresses it. '
                        'Do not duplicate the same assertion through both routes. '+t.TEXT+
                        ' belongs ONLY to the inherited validity route; named roles use target rawText.'})
    return {'version': VERSION, 'enabled': True, 'owners': owners,
        'position_values': {'normalized_formats': 'YYYY/YYYY-MM/YYYY-MM-DD/ISO datetime',
            'precision': ['year', 'month', 'day', 'datetime'],
            'modifier': ['NONE', 'START', 'MID', 'END', 'APPROX', 'BEFORE', 'AFTER'],
            'status': ['current_at_source', 'historical_at_source', 'future_at_source', 'unknown'],
            'unknown_boundary': 'Keep unknown; never manufacture a month, day or endpoint.'},
        'interval_shape': {'owner': 'business entity/record', 'predicate': 'chosen Schema role',
            'target_class': t.INTERVAL, 'beginning': t.BEGIN, 'end': t.END, 'boundary_class': t.POSITION},
        'boundary_rule': 'Extract explicitly stated endpoints at their stated precision. Splitting '
                         '2004–2008 into year 2004 and year 2008 is extraction, not invention. '
                         'Never add a month/day, infer dates from a duration, or bridge separate spells. '
                         'A combined range is not one TemporalPosition. Raw-only positions are for '
                         'unresolved POINT expressions, not substitutes for explicit intervals.'}


def stated_year_intervals(text):
    """Conservative hints for fully explicit four-digit ranges, not a date inference engine."""
    result = []
    for part in re.split(r'\s*[;,]\s*|\s+and\s+', text.strip()):
        match = re.fullmatch(r'(\d{4})\s*(?:[-–—]|to|through)\s*(\d{4})', part)
        if not match or not 1 <= int(match[1]) <= int(match[2]) <= 9999:
            return []
        result.append({'beginning': match[1], 'end': match[2], 'precision': 'year',
                       'raw_expression': part})
    return result


def repair_plans(issues, candidate, schema, source):
    """Annotate model IDs and possible operations; uncertain owners remain alternatives."""
    if not t.active(schema):
        return issues
    def strip(eid):
        return eid.removeprefix('WholeSource_')
    entities = {strip(e['id']): e for e in candidate['entities']}
    data, edges = candidate['data_facts'], candidate['object_facts']
    roles = t.role_properties(schema)
    groups = t.source_groups(source)

    def provenance(item):
        return {groups.get(ev['source_id'], 'unit:'+ev['source_id']) for ev in item.get('evidence', [])}

    def raw_values(eid):
        return [f for f in data if strip(f['subject']) == eid and f['predicate'] == t.RAW]

    def role_raw_values(eid):
        return raw_values(eid) + [raw for edge in edges if strip(edge['subject']) == eid
            and edge['predicate'] in (t.BEGIN, t.END) for raw in raw_values(strip(edge['object']))]

    def bindings(position_id, raw, existing_interval=None):
        choices = []
        for owner_id, owner in entities.items():
            if owner['class_id'].startswith(t.PREFIX):
                continue
            applicable = [p for p in roles.values() if s.subclass(owner['class_id'], p['domain'], schema)]
            if not applicable and s.subclass(owner['class_id'], t.RECORD, schema):
                applicable = [{'id': t.AT, 'range': t.POSITION}, {'id': t.DURING, 'range': t.INTERVAL}]
            matches = [f for f in data if strip(f['subject']) == owner_id
                       and (not f['predicate'].startswith(t.PREFIX) or f['predicate'] == t.TEXT) and raw['value']
                       and raw['value'] in str(f['value']) and provenance(f) & provenance(raw)]
            if not matches:
                continue
            for prop in applicable:
                if existing_interval and prop['range'] != t.INTERVAL:
                    continue
                explicit_ranges = stated_year_intervals(raw['value'])
                if explicit_ranges and prop['range'] == t.POSITION:
                    continue
                interval_id = 'repair_interval_'+s.digest([owner_id, prop['id'], position_id])[:10]
                choices.append({'owner_id': owner_id, 'owner_class': owner['class_id'],
                    'predicate': prop['id'], 'required_target_class': prop['range'],
                    'matching_literal_fact_ids': [strip(f['id']) for f in matches],
                    'source_ids': sorted({ev['source_id'] for f in matches for ev in f['evidence']}),
                    'suggested_connections': [{'subject': owner_id, 'predicate': prop['id'],
                        'object': existing_interval or (interval_id+'_'+str(i+1)
                            if prop['range'] == t.INTERVAL else position_id)}
                        for i in range(max(1, len(explicit_ranges))
                            if prop['range'] == t.INTERVAL and not existing_interval else 1)],
                    'explicit_year_boundaries': explicit_ranges,
                    'operations': ['Reuse the existing interval '+existing_interval+' and its stated boundaries.'
                        if existing_interval else 'Create one '+t.INTERVAL+' per explicitly stated interval; connect '
                        'its '+t.BEGIN+'/'+t.END+' to separate '+t.POSITION+' nodes. Give boundaries '
                        'exact rawText and only supported normalizedValue/precision.'
                        if prop['range'] == t.INTERVAL else 'Reuse the source-supported point node.',
                        ('Keep the business participant edges. Cite the supplied original sources on '
                         'the owner-to-time edge and all boundary facts.'),
                        ('Replace the disconnected combined-range position only after preserving all '
                         'its supported temporal information in the connected interval(s).')],
                    'selection': 'Candidate only: confirm the business time role from the original '
                                 'source. Do not apply all alternatives or invent a missing endpoint.'})
        return choices[:8]

    for issue in issues:
        ids = issue.get('model_ids', [])
        if issue['code'] == 'domain_range_mismatch' and issue.get('role') == 'object' and issue.get('expected_class') == t.INTERVAL:
            fact = next((f for f in edges if strip(f['id']) == strip(issue['fact_id'])), None)
            if fact:
                raw = raw_values(strip(fact['object']))
                issue['repair_plan'] = {'fact_id': strip(fact['id']), 'owner_id': strip(fact['subject']),
                    'predicate': fact['predicate'], 'wrong_target_id': strip(fact['object']),
                    'required_target_class': t.INTERVAL,
                    'explicit_year_boundaries': [bound for f in raw for bound in stated_year_intervals(f['value'])],
                    'operations': [('Keep this owner and predicate. Replace the wrong point target by '
                        'a source-supported interval with beginning/end positions at stated precision. '
                        'Preserve participants and evidence; do not add unexpressed calendar parts.')]}
        elif issue['code'] == 'orphan_temporal_position':
            for eid in ids:
                raws = raw_values(eid)
                if not raws:
                    continue
                choices = [choice for raw in raws for choice in bindings(eid, raw)]
                issue['repair_plan'] = {'time_node_id': eid, 'raw_texts': [f['value'] for f in raws],
                    'candidate_bindings': choices,
                    'unresolved_action': 'If no candidate matches, inspect original source and Schema '
                        'before linking. Do not guess an owner from equal labels or a shared date.'}
        elif issue['code'] == 'orphan_temporal_interval':
            for eid in ids:
                raws = role_raw_values(eid)
                choices = [choice for raw in raws for choice in bindings(eid, raw, existing_interval=eid)]
                unique = {(c['owner_id'], c['predicate']): c for c in choices}
                issue['repair_plan'] = {'interval_id': eid, 'candidate_bindings': list(unique.values()),
                    'unresolved_action': 'Reuse this interval only when the cited source identifies '
                        'the owner and business role. No candidate authorizes guessing identity.'}
        elif issue['code'] == 'temporal_text_without_connection':
            for owner_id in ids:
                texts = [f for f in data if strip(f['subject']) == owner_id and f['predicate'] == t.TEXT]
                named = [f for f in edges if strip(f['subject']) == owner_id and f['predicate'] in roles]
                matching = [f for f in named if role_raw_values(strip(f['object'])) and any(
                    all(raw['value'] in text['value'] and provenance(raw) & provenance(text) & provenance(f)
                        for raw in role_raw_values(strip(f['object']))) for text in texts)]
                issue['repair_plan'] = {'owner_id': owner_id,
                    'generic_text_fact_ids': [strip(f['id']) for f in texts],
                    'existing_named_role_edges': [{'id': strip(f['id']), 'subject': owner_id,
                        'predicate': f['predicate'], 'object': strip(f['object'])} for f in matching],
                    'operations': ['If timeText merely repeats these named-role times, remove the '
                        'listed generic text fact; preserve the named-role edge and target rawText. '
                        'Do not add a duplicate validAt/validDuring solely to satisfy a redundant helper.'
                        if matching else 'Choose a source-supported declared role or inherited validity '
                        'route for this fact. If using a named role, move the original time expression '
                        'to its target rawText; otherwise connect validAt/validDuring to the correct '
                        'point/interval and retain timeText. Do not conflate other dates on this owner.']}
        elif issue['code'] == 'empty_temporal_interval':
            for interval_id in ids:
                interval = entities.get(interval_id, {})
                incoming = [f for f in edges if strip(f['object']) == interval_id
                            and f['predicate'] in {t.DURING, *roles}]
                issue['repair_plan'] = {'interval_id': interval_id,
                    'owner_connections': [{'subject': strip(f['subject']), 'predicate': f['predicate'],
                                           'object': interval_id} for f in incoming],
                    'source_quotes': interval.get('evidence', []),
                    'operations': ['Keep this interval and its owner relation. Extract stated beginning/end '
                        'positions from the cited expression, link with '+t.BEGIN+'/'+t.END+
                        ', preserve source precision, and leave any genuinely missing boundary unknown. '
                        'A duration alone does not justify calendar endpoints; report that limitation.']}
    return issues
