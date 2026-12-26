"""Source-owned extraction segments, atomic acceptance and bounded generation."""
import json
import re
from collections import Counter
from copy import deepcopy

from . import graph_coverage_v6 as coverage
from . import sequential_schema_v4 as s
from . import temporal_foundation_v6 as timecore
from .graph_execution_policy_v6 import POLICY, partition
from .prompt_templates_v6 import load_prompt

VERSION = 'source-owned-segments-v2'
OUTPUT_LIMIT = 150000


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


def focused_source(source, part):
    focused = deepcopy(source)
    owned = set(part['owned_source_ids'])
    headers = set(source['table'].get('header_rows', []))
    focused['table']['cells'] = [c for c in focused['table']['cells'] if c['id'] in owned or c['row'] in headers]
    focused['paragraphs'] = [p for p in focused['paragraphs'] if p['id'] in owned]
    return focused


def split_segment(source, part):
    owned = set(part['owned_source_ids'])
    if part['kind'] == 'table':
        rows = {}
        for c in source['table']['cells']:
            if c['id'] in owned:
                rows.setdefault(c['row'], []).append(c['id'])
        groups = list(rows.values())
    else:
        groups = [[sid] for sid in part['owned_source_ids']]
    if len(groups) < 2:
        return []
    middle = len(groups)//2
    return [{'id': part['id']+'_'+suffix, 'kind': part['kind'], 'parent_id': part['id'],
             'owned_source_ids': [sid for group in half for sid in group]}
            for suffix, half in [('A', groups[:middle]), ('B', groups[middle:])]]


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
            target = next(item for item in raw['entities'] if item['id'] == e['id'])
            evidence = {s.digest(ev): ev for ev in target['evidence'] + e['evidence']}
            target['evidence'] = list(evidence.values())
            continue
        raw['entities'].append({**deepcopy(e), 'id': remap[e['id']]})
    known = {e['id'] for e in raw['entities']}
    for group in ('object_facts', 'data_facts'):
        for f in page[group]:
            if not owned & {e['source_id'] for e in f['evidence']}:
                raise ValueError('SEGMENT_OWNERSHIP: defer this fact to its owning segment: '
                    +str({'id': f['id'], 'predicate': f['predicate'],
                          'cited_sources': [e['source_id'] for e in f['evidence']]})+
                    '. Context identifies participants; their independent properties are extracted later. '
                    'Do not emit unrelated names, dates or capacities merely because the participant is mentioned.')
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


GUIDANCE = load_prompt('segmented_build')


def build_whole(client, prompt, payload, schema, source, context, cache, model, expand):
    """Extract one complete source; validation retries never split its material."""
    from .graph_build_review_v6 import (
        Experience,
        GraphValidationError,
        expanded_issues,
        locate_issues,
        raw_issues,
    )
    from .temporal_graph_feedback_v6 import construction_plan
    part = {'id': 'WholeSource', 'kind': 'whole_source',
            'owned_source_ids': list(s.source_material(source))}
    limited = SegmentClient(client)
    empty = {'entities': [], 'object_facts': [], 'data_facts': [], 'issues': []}
    experience = Experience(limited.env)
    selected_experience = experience.select(schema)
    temporal_plan = construction_plan(schema)
    coverage_plan = coverage.plan(client, schema, source, cache)
    reviews = []
    coverage_reviews = []
    review_folder = cache/'graph_reviews'/s.digest([schema, source, prompt, selected_experience, coverage_plan])[:20]
    s.save(review_folder/'experience_used.json', selected_experience)

    def validate(page):
        coverage_graph = page
        issues = raw_issues(page, schema, source)
        if not issues:
            try:
                candidate = combine(empty, page, part)
                accepted = expand(candidate, source, schema, context)
                coverage_graph = accepted
                issues, _quality = expanded_issues(accepted, schema)
                if issues:
                    issues = locate_issues(issues, candidate, schema, source)
            except (ValueError, KeyError, TypeError) as exc:
                issues = [{'code': 'graph_validation', 'message': str(exc)[:1800]}]
        # Check omissions even when existing facts have structural errors. Both
        # must reach the SAME correction loop while S stays fixed.
        coverage_review = coverage.assess(coverage_plan, coverage_graph, schema)
        coverage_reviews.append(coverage_review)
        issues.extend(coverage_review['issues'])
        blocking, advisory = partition(issues)
        s.save(review_folder/'coverage_validation.json', {'reviews': coverage_reviews})
        reviews.append({'validation': len(reviews)+1, 'passed': not blocking,
            'quality_passed': not issues, 'issues': issues, 'blocking_issues': blocking,
            'advisory_issues': advisory, 'execution_policy': POLICY})
        s.save(review_folder/'validation.json', {'version': 'graph-review-v1', 'reviews': reviews})
        if blocking:
            experience.observe(blocking)
            raise GraphValidationError(issues)
        return page

    guidance = ('\nExecution scope: source contains the COMPLETE table and linked passages. '
                'Extract all in-scope facts together in one complete JSON graph. '
                'Resolve evidenced table/text identity and cross-sentence references jointly; '
                'reuse one entity ID for supported identity. Include source-specific entity evidence '
                'where facts from different units refer to that entity, and complete temporal paths '
                'with the supporting participant, relation and raw-time evidence. '
                'There are no extraction segments, deferred units or previously accepted entities.')
    guidance += ('\nOn validation failure, validation_feedback gives concrete diagnostics and '
                 'previous_invalid_response is your previous graph. Correct it and return a COMPLETE '
                 'graph, keeping supported valid facts. At most three generation attempts are allowed. '
                 'graph_experience is advisory; current Schema and original sources take precedence.')
    guidance += ('\nQuality observations about source coverage, identity descriptors, time provenance '
                 'or semantic completeness are advisory. Only structural execution failures require '
                 'regeneration. Preserve uncertainty and report unresolved observations without inventing facts.')
    page, key = s.invoke(limited, prompt+guidance, {**payload, 'source': source,
        'extraction_mode': 'whole_source_v2', 'graph_experience': selected_experience,
        'temporal_construction_plan': temporal_plan, 'extraction_coverage_plan': coverage_plan},
        model, validate, cache/'whole_source')
    experience.recovered()
    clean = expand(combine(empty, page, part), source, schema, context)
    clean['source_schema_coverage'] = coverage.assess(coverage_plan, clean, schema)
    clean['whole_source_extraction'] = {'version': 'whole-source-v2', 'passed': True,
        'source_unit_count': len(part['owned_source_ids']), 'request_key': key,
        'automatic_splitting': False, 'semantic_completeness_verified': False,
        'output_limit_per_call': limited.env['LLM_MAX_TOKENS'], 'validation_limit': 3,
        'validation_count': len(reviews), 'review_path': str(review_folder/'validation.json'),
        'execution_policy': POLICY, 'quality_passed': reviews[-1]['quality_passed'],
        'advisory_issue_count': len(reviews[-1]['advisory_issues']),
        'experience_mode': experience.mode, 'experience_sha256': s.digest(selected_experience),
        'coverage_plan_sha256': s.digest(coverage_plan)}
    return clean, key


def build(client, prompt, payload, schema, source, context, cache, model, expand):
    plan = segments(source)
    folder = cache/'segments'/s.digest([VERSION, source, schema, prompt])[:20]
    s.save(folder/'plan.json', {'version': VERSION, 'segments': plan, 'all_source_units_owned': True})
    raw = {'entities': [], 'object_facts': [], 'data_facts': [], 'issues': []}
    receipts, keys, clean = [], [], None
    pending = deepcopy(plan)
    splits = []
    limited = SegmentClient(client)
    while pending:
        part = pending.pop(0)
        target = folder/part['id']
        feedback = None
        for attempt in range(2):
            def validate(page, raw=raw, part=part):
                candidate = combine(raw, page, part)
                accepted = expand(candidate, source, schema, context)
                if not accepted.get('binding_report', {}).get('passed', True):
                    raise ValueError('SEGMENT_BINDING: '+str(accepted['binding_report']['issues'][-6:]))
                temporal = timecore.audit(schema, accepted)
                if temporal.get('errors'):
                    raise ValueError('SEGMENT_TEMPORAL: correct time roles, values and source-backed business connections: '
                                     +str(temporal['errors'][:4]))
                return page
            try:
                cached_page = target/'accepted_raw.json'
                loaded = cached_page.exists() and not attempt
                if loaded:
                    page = validate(model.model_validate(json.loads(cached_page.read_text(encoding='utf-8'))).model_dump())
                    key = 'revalidated_artifact_'+s.digest(page)
                else:
                    page, key = s.invoke(limited, prompt+GUIDANCE,
                        {'extraction_segment': part, 'source': focused_source(source, part),
                         'accepted_entities': raw['entities'], 'segment_feedback': feedback,
                         **{k: v for k, v in payload.items() if k != 'source'}, 'context_source': source},
                        model, validate, target/f'attempt_{attempt:02d}'/'cache')
                raw = combine(raw, page, part)
                clean = expand(raw, source, schema, context)
                keys.append(key)
                s.save(target/'accepted_raw.json', page)
                receipt = {'segment': part['id'], 'owned_source_ids': part['owned_source_ids'],
                           'passed': True, 'request_key': key, 'attempt': attempt,
                           'entity_count': len(page['entities']), 'object_fact_count': len(page['object_facts']),
                           'data_fact_count': len(page['data_facts']), 'semantic_completeness_verified': False}
                receipt['loaded_revalidated'] = loaded
                receipts.append(receipt)
                s.save(target/'receipt.json', receipt)
                s.save(folder/'progress.json', {'accepted': receipts, 'complete': not pending, 'splits': splits})
                break
            except (ValueError, s.ModelOutputTruncatedError) as exc:
                feedback = str(exc)[:2400]
                s.save(target/f'failure_{attempt:02d}.json', {'error': feedback, 'accepted': False,
                       'stream_entities_seen': limited.guard.count if limited.guard else 0})
                if attempt:
                    children = split_segment(source, part)
                    if children:
                        pending[0:0] = children
                        splits.append({'parent': part['id'], 'children': children, 'reason': feedback})
                        s.save(target/'split.json', splits[-1])
                        s.save(folder/'progress.json', {'accepted': receipts, 'complete': False, 'splits': splits})
                        break
                    raise ValueError('SEGMENT_FAILED '+part['id']+': '+feedback) from exc
    if clean is None:
        clean = expand(raw, source, schema, context)
    covered = [sid for r in receipts for sid in r['owned_source_ids']]
    if len(covered) != len(set(covered)) or set(covered) != set(s.source_material(source)):
        raise ValueError('Accepted segment leaves do not cover the complete source exactly once')
    clean['segmented_extraction'] = {'version': VERSION, 'passed': True, 'splits': splits,
        'segments': receipts, 'source_unit_count': len(s.source_material(source)),
        'semantic_completeness_verified': False, 'output_limit_per_call': limited.env['LLM_MAX_TOKENS']}
    return clean, s.digest(keys)
