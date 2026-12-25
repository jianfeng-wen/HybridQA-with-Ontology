"""Source-owned extraction segments, atomic acceptance and bounded generation."""
import json
import re
from collections import Counter
from copy import deepcopy

from . import sequential_schema_v4 as s
from . import temporal_foundation_v6 as timecore

VERSION = 'source-owned-segments-v1'
OUTPUT_LIMIT = 12288


def segments(source, rows_per_segment=5, passages_per_segment=4):
    if rows_per_segment < 1 or passages_per_segment < 1:
        raise ValueError('Segment sizes must be positive')
    rows = {}
    for cell in source['table']['cells']:
        rows.setdefault(cell['row'], []).append(cell['id'])
    groups = [list(rows)[i:i+rows_per_segment] for i in range(0, len(rows), rows_per_segment)]
    units = [('table', [sid for row in group for sid in rows[row]]) for group in groups]
    paragraphs = source['paragraphs']
    units += [('text', [p['id'] for p in paragraphs[i:i+passages_per_segment]])
              for i in range(0, len(paragraphs), passages_per_segment)]
    result = [{'id': f'Segment_{i:03d}', 'kind': kind, 'owned_source_ids': ids}
              for i, (kind, ids) in enumerate(units, 1)]
    owned = [sid for part in result for sid in part['owned_source_ids']]
    if len(owned) != len(set(owned)) or set(owned) != set(s.source_material(source)):
        raise ValueError('Segments must cover every source unit exactly once')
    return result


def evidence_key(items):
    return sorted((e['source_id'], e['quote']) for e in items)


class RepetitionError(ValueError):
    pass


class StreamGuard:
    """Inspect complete entity objects as text arrives, without accepting partial JSON."""
    def __init__(self):
        self.text, self.position, self.done = '', None, False
        self.seen, self.sequence, self.count = Counter(), [], 0

    def feed(self, text):
        self.text += text
        if self.done:
            return
        if self.position is None:
            match = re.search(r'"entities"\s*:\s*\[', self.text)
            if not match:
                return
            self.position = match.end()
        decoder = json.JSONDecoder()
        while self.position < len(self.text):
            while self.position < len(self.text) and self.text[self.position] in ' \r\n\t,':
                self.position += 1
            if self.position == len(self.text):
                return
            if self.text[self.position] == ']':
                self.done = True
                return
            try:
                item, end = decoder.raw_decode(self.text, self.position)
            except json.JSONDecodeError:
                return
            self.position = end
            if not isinstance(item, dict):
                continue
            key = s.digest([item.get('class_id'), item.get('label'), evidence_key(item.get('evidence', []))])
            self.seen[key] += 1
            self.sequence.append(key)
            self.count += 1
            repeated_time = item.get('class_id') in (timecore.POSITION, timecore.INTERVAL) and self.seen[key] >= 4
            cycle = any(self.sequence[-n:] == self.sequence[-2*n:-n] == self.sequence[-3*n:-2*n]
                        for n in range(3, min(16, len(self.sequence)//3)+1))
            if repeated_time or cycle:
                raise RepetitionError('GENERATION_REPETITION: repeated source-identical entities; '
                                      'reuse IDs and emit each assertion once, or clarify distinct scopes')


class SegmentClient:
    def __init__(self, client):
        self.client = client
        self.env = {**getattr(client, 'env', {}),
                    'LLM_MAX_TOKENS': str(min(int(getattr(client, 'env', {}).get('LLM_MAX_TOKENS', OUTPUT_LIMIT)), OUTPUT_LIMIT))}
        self.protocol = getattr(client, 'protocol', 'unknown')
        self.guard = None

    def complete(self, prompt, payload):
        self.guard = StreamGuard()
        if hasattr(self.client, 'complete_guarded'):
            return self.client.complete_guarded(prompt, payload, on_text=self.guard.feed,
                                                max_tokens=int(self.env['LLM_MAX_TOKENS']))
        result = self.client.complete(prompt, payload)
        self.guard.feed(result[0])
        return result


def duplicate_audit(graph, registry=()):
    entities = {e['id']: e for e in [*registry, *graph['entities']]}

    def anchor(eid):
        e = entities.get(eid, {})
        return [e.get('class_id'), e.get('label'), evidence_key(e.get('evidence', []))]

    seen, errors = {}, []
    for e in graph['entities']:
        incident = []
        for f in graph['object_facts']:
            if f['subject'] == e['id']:
                incident.append(['out', f['predicate'], f['object']])
            if f['object'] == e['id']:
                incident.append(['in', f['predicate'], f['subject']])
        incident += [['value', f['predicate'], f['value'], f.get('unit'), f.get('unit_ref')]
                     for f in graph['data_facts'] if f['subject'] == e['id']]
        token = s.digest([anchor(e['id']), sorted(incident, key=s.digest)])
        if token in seen:
            errors.append({'kind': 'indistinguishable_entities', 'ids': [seen[token], e['id']]})
        seen[token] = e['id']
    for group in ('object_facts', 'data_facts'):
        seen = {}
        for f in graph[group]:
            token = s.digest([f['subject'], f['predicate'], f.get('object', f.get('value')),
                              f.get('unit'), f.get('unit_ref'), evidence_key(f['evidence'])])
            if token in seen:
                errors.append({'kind': 'repeated_assertion', 'ids': [seen[token], f['id']]})
            seen[token] = f['id']
    return {'passed': not errors, 'errors': errors}


def combine(previous, page, segment):
    audit = duplicate_audit(page, previous['entities'])
    if not audit['passed']:
        raise ValueError('SEGMENT_DUPLICATES: '+str(audit['errors'][:8])+
                         '. Reuse an identity only with evidence; distinguish participants/time if genuinely different.')
    owned = set(segment['owned_source_ids'])
    existing = {e['id']: e for e in previous['entities']}
    ids = [e['id'] for e in page['entities']]
    if len(ids) != len(set(ids)):
        raise ValueError('SEGMENT_IDS: duplicate entity IDs')
    remap = {eid: eid if eid in existing else segment['id']+'_'+eid for eid in ids}
    raw = deepcopy(previous)
    for e in page['entities']:
        if e['id'] in existing:
            if any(e[k] != existing[e['id']][k] for k in ('class_id', 'label')):
                raise ValueError('SEGMENT_IDS: a registered ID cannot change meaning')
            continue
        raw['entities'].append({**deepcopy(e), 'id': remap[e['id']]})
    known = {e['id'] for e in raw['entities']}
    for group in ('object_facts', 'data_facts'):
        for f in page[group]:
            if not owned & {e['source_id'] for e in f['evidence']}:
                raise ValueError('SEGMENT_OWNERSHIP: fact must cite an owned source unit; context is not an extraction backlog')
            f = deepcopy(f)
            f['id'] = segment['id']+'_'+f['id']
            f['subject'] = remap.get(f['subject'], f['subject'])
            if group == 'object_facts':
                f['object'] = remap.get(f['object'], f['object'])
            if f['subject'] not in known or (group == 'object_facts' and f['object'] not in known):
                raise ValueError('SEGMENT_IDS: unknown participant; emit or reuse an evidenced entity')
            raw[group].append(f)
    raw['issues'] = list(dict.fromkeys(raw['issues']+page.get('issues', [])))
    return raw


GUIDANCE = """
Segmented extraction: one shared Schema and one accumulating source graph, not per-query graphs.
The full original source is context. Extract facts ONLY from extraction_segment.owned_source_ids.
Other units explain references, headers, participants and cross-sentence subjects. Each emitted fact
must cite at least one owned unit. Emit context entities when needed as participants. Consult the
accepted entity registry and reuse its exact ID only for source-supported identity; never merge by
label alone. New IDs must not redefine a registered entity. Do not repeat the registry or prior facts.
Keep each temporal assertion atomic: business participants, interval/position links and values in
this segment when its evidence is owned. Time/status/quantity are different; an entity label is not
a time value. Do not enumerate every phrase as a TemporalPosition. Finish a complete bounded JSON;
report Schema gaps rather than expanding an entity list. No source units are omitted overall.
"""


def build(client, prompt, payload, schema, source, context, cache, model, expand):
    plan = segments(source)
    folder = cache/'segments'/s.digest([VERSION, source, schema, prompt])[:20]
    s.save(folder/'plan.json', {'version': VERSION, 'segments': plan, 'all_source_units_owned': True})
    raw = {'entities': [], 'object_facts': [], 'data_facts': [], 'issues': []}
    receipts, keys, clean = [], [], None
    limited = SegmentClient(client)
    for part in plan:
        target = folder/part['id']
        feedback = None
        for attempt in range(2):
            def validate(page, raw=raw, part=part):
                candidate = combine(raw, page, part)
                accepted = expand(candidate, source, schema, context)
                if not accepted.get('binding_report', {}).get('passed', True):
                    raise ValueError('SEGMENT_BINDING: '+str(accepted['binding_report']['issues'][-6:]))
                temporal = timecore.audit(schema, accepted)
                orphan = [e for e in temporal.get('errors', []) if e.get('code', '').startswith('orphan_temporal_')]
                if orphan:
                    raise ValueError('SEGMENT_TEMPORAL: attach every emitted time node to a business fact: '+str(orphan[:4]))
                return page
            try:
                page, key = s.invoke(limited, prompt+GUIDANCE,
                    {**payload, 'extraction_segment': part, 'accepted_entities': raw['entities'],
                     'segment_feedback': feedback}, model, validate, target/f'attempt_{attempt:02d}'/'cache')
                raw = combine(raw, page, part)
                clean = expand(raw, source, schema, context)
                keys.append(key)
                s.save(target/'accepted_raw.json', page)
                receipt = {'segment': part['id'], 'owned_source_ids': part['owned_source_ids'],
                           'passed': True, 'request_key': key, 'attempt': attempt,
                           'entity_count': len(page['entities']), 'object_fact_count': len(page['object_facts']),
                           'data_fact_count': len(page['data_facts']), 'semantic_completeness_verified': False}
                receipts.append(receipt)
                s.save(target/'receipt.json', receipt)
                s.save(folder/'progress.json', {'accepted': receipts, 'complete': len(receipts) == len(plan)})
                break
            except (ValueError, s.ModelOutputTruncatedError) as exc:
                feedback = str(exc)[:2400]
                s.save(target/f'failure_{attempt:02d}.json', {'error': feedback, 'accepted': False,
                       'stream_entities_seen': limited.guard.count if limited.guard else 0})
                if attempt:
                    raise ValueError('SEGMENT_FAILED '+part['id']+': '+feedback) from exc
    if clean is None:
        clean = expand(raw, source, schema, context)
    clean['segmented_extraction'] = {'version': VERSION, 'passed': len(receipts) == len(plan),
        'segments': receipts, 'source_unit_count': len(s.source_material(source)),
        'semantic_completeness_verified': False, 'output_limit_per_call': limited.env['LLM_MAX_TOKENS']}
    return clean, s.digest(keys)
