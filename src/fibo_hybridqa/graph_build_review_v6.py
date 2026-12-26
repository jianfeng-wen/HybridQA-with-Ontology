"""Actionable graph validation and corpus-free, validator-derived experience."""
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from . import sequential_schema_v4 as s

VERSION = 'graph-review-v1'
# Only these reviewed rules can enter persistent memory. Never persist model text,
# source quotations, question IDs, entity values, answers, or free-form advice.
RULES = {
    'duplicate_entity_id': 'Declare each entity ID exactly once; reuse that ID in facts.',
    'duplicate_fact_id': 'Give each distinct fact a unique ID and emit each assertion once.',
    'indistinguishable_entities': 'Inspect participants, time and evidence before removing a duplicate; equal labels alone do not prove identity.',
    'repeated_assertion': 'Emit an identical assertion once; retain genuinely different participants and time scopes.',
    'unknown_class': 'Use a declared Schema class ID; report missing concepts without inventing classes.',
    'unknown_predicate': 'Use a declared predicate of the correct object/data kind.',
    'unknown_entity': 'Declare every referenced entity and cite source evidence for its identity.',
    'domain_range_mismatch': 'Match each predicate domain/range including inheritance. If a range is TemporalInterval, create an interval with stated boundary positions; do not label a TemporalPosition with a range. Do not invent boundaries for a duration.',
    'invalid_evidence': 'Cite existing source IDs and exact original quotations; never invent or borrow evidence.',
    'identity_attribute_missing': 'Extract declared name/code/identity attributes as literal facts; an entity label is insufficient. Use only supported values.',
    'orphan_temporal_position': 'Follow the source-scoped candidate binding: an explicit range needs an interval linked to its business owner and separate boundary positions. Splitting stated years is extraction; adding missing month/day is invention. Remove a redundant range position only after preserving the connected interval information.',
    'orphan_temporal_interval': 'Connect each relevant interval to its business record through the declared role.',
    'empty_temporal_interval': 'An interval needs at least one explicitly stated boundary; retain unknown boundaries without guessing.',
    'temporal_provenance_mismatch': 'Ground the owner, participant, time expression and connecting edges in a common paragraph or trusted table row. Add explicit identity evidence only when supported.',
    'temporal_raw_text_required': 'Give each time position one exact source temporal expression via the declared rawText property.',
    'temporal_text_without_connection': 'Choose one route per assertion. Named time-role edges use target rawText, not generic timeText. Remove a redundant generic timeText only if it duplicates the existing named-role time; genuine inherited validity uses validAt/validDuring.',
    'temporal_value_invalid': 'Keep a normalized point value only at stated year/month/day/datetime precision. Explicit ranges belong to intervals with source-supported boundary positions, not a range string in normalizedValue. Durations alone do not provide endpoints.',
    'graph_validation': 'Correct the concrete validator errors using current Schema and corpus; return a complete graph, preserving valid facts. Do not change Schema or invent facts to pass.',
    'source_supported_fact_missing': 'Re-read the witnessed source clause and instantiate its Schema-supported subject, property and participants. A citation or label is not a property fact. Do not force classes without evidence.',
}


class GraphValidationError(ValueError):
    def __init__(self, issues):
        counts = Counter(i['code'] for i in issues)
        shown, per_code = [], Counter()
        affected = {}
        # Keep multiple root causes visible instead of flooding the feedback with
        # every occurrence of the first error. The receipt retains the full list.
        for issue in issues:
            identifiers = issue.get('model_ids') or issue.get('entity_or_fact_ids') or [
                issue.get('fact_id') or issue.get('entity_id') or issue.get('item_id') or issue.get('check_id')]
            group = affected.setdefault(issue['code'], [])
            for identifier in identifiers:
                if identifier and identifier not in group and len(group) < 64:
                    group.append(identifier)
            if per_code[issue['code']] < 2 and len(shown) < 24:
                shown.append({k: v for k, v in issue.items() if k != 'repair_plan'})
                per_code[issue['code']] += 1
        self.issues = issues
        self.feedback = {'stage': 'whole_source_graph_validation',
            'error_count': len(issues), 'error_counts': dict(counts), 'diagnostics': shown,
            'affected_ids': affected,
            'missing_facts': [issue for issue in issues if issue['code'] == 'source_supported_fact_missing'],
            'temporal_repairs': [{'code': issue['code'], **issue['repair_plan']} for issue in issues
                                 if issue.get('repair_plan')][:64],
            'omitted_examples': len(issues)-len(shown),
            'instruction': 'Repair these errors in the previous graph and return the COMPLETE corrected graph. Preserve supported valid facts. Schema is fixed; never fabricate evidence or temporal boundaries.'}
        super().__init__('WHOLE_SOURCE_VALIDATION: '+json.dumps(self.feedback, ensure_ascii=False))


def raw_issues(page, schema, source):
    """Inspect model IDs before normalization can omit incompatible edges."""
    issues = []
    material = s.source_material(source)
    classes = {c['id'] for c in schema['classes']}
    entities = {e['id']: e for e in page['entities']}
    properties = {kind: {p['id']: p for p in schema[kind]} for kind in
                  ('object_properties', 'data_properties')}

    def add(code, **details):
        issues.append({'code': code, **details, 'repair': RULES.get(code, RULES['graph_validation'])})

    for kind in ('entities', 'object_facts', 'data_facts'):
        repeated = Counter(item['id'] for item in page[kind])
        for identifier, count in repeated.items():
            if count > 1:
                add('duplicate_entity_id' if kind == 'entities' else 'duplicate_fact_id',
                    item_id=identifier, occurrences=count, item_kind=kind)
        for item in page[kind]:
            try:
                evidence_item = deepcopy(item)
                s.repair_evidence_spacing([evidence_item], material)
                s.check_evidence(evidence_item['evidence'], material)
            except (ValueError, KeyError) as exc:
                add('invalid_evidence', item_id=item['id'], message=str(exc)[:500])
    for entity in page['entities']:
        if entity['class_id'] not in classes:
            add('unknown_class', entity_id=entity['id'], actual_class=entity['class_id'])
    for kind, prop_kind in [('object_facts', 'object_properties'), ('data_facts', 'data_properties')]:
        for fact in page[kind]:
            prop = properties[prop_kind].get(fact['predicate'])
            if prop is None:
                add('unknown_predicate', fact_id=fact['id'], predicate=fact['predicate'], item_kind=kind)
                continue
            for role in ('subject', 'object') if kind == 'object_facts' else ('subject',):
                entity = entities.get(fact[role])
                if entity is None:
                    add('unknown_entity', fact_id=fact['id'], role=role, entity_id=fact[role])
                    continue
                expected = prop['domain' if role == 'subject' else 'range']
                actual = entity['class_id']
                if actual in classes and not s.subclass(actual, expected, schema):
                    add('domain_range_mismatch', fact_id=fact['id'], predicate=fact['predicate'],
                        role=role, entity_id=entity['id'], label=entity['label'],
                        actual_class=actual, expected_class=expected)
    # Import lazily: the extraction module also imports this review module.
    from .segmented_graph_v6 import duplicate_audit
    for issue in duplicate_audit(page)['errors']:
        add(issue['kind'], entity_or_fact_ids=issue['ids'])
    from .temporal_graph_feedback_v6 import repair_plans
    return repair_plans(issues, page, schema, source)


def expanded_issues(graph, schema):
    from .graph_quality_v6 import assess_graph_quality
    # A source is only part of a batch: do not require association classes that
    # belong to other sources. Identity, binding and temporal checks still apply.
    quality = assess_graph_quality(schema, graph, coverage={})
    issues = [deepcopy(i) for i in quality['issues'] if i.get('severity') == 'critical']
    for issue in issues:
        issue['repair'] = RULES.get(issue['code'], RULES['graph_validation'])
    # Return quality separately; the caller attaches it only after acceptance.
    return issues, quality


def locate_issues(issues, candidate, schema, source):
    """Translate generated audit IDs back to model IDs and concise node details."""
    from .graph_identity_v6 import normalize_graph_ids
    _, identity = normalize_graph_ids(candidate, schema, source['context_id'])
    originals = {}
    for row in identity['id_map']:
        originals.setdefault(row['generated_id'], []).append(row['model_id'].removeprefix('WholeSource_'))
    entities = {e['id'].removeprefix('WholeSource_'): e for e in candidate['entities']}
    for issue in issues:
        identifier = issue.get('item_id') or issue.get('entity_id')
        if identifier and identifier.removeprefix('WholeSource_') in entities:
            originals.setdefault(identifier, [identifier.removeprefix('WholeSource_')])
        if identifier in originals:
            issue['model_ids'] = originals[identifier]
            issue['entities'] = [{'id': eid, 'class_id': entities[eid]['class_id'],
                                  'label': entities[eid]['label']}
                                 for eid in originals[identifier] if eid in entities]
    from .temporal_graph_feedback_v6 import repair_plans
    return repair_plans(issues, candidate, schema, source)


class Experience:
    """Single-process local memory, atomic writes, fixed-size rule vocabulary."""
    def __init__(self, env):
        configured = env.get('GRAPH_EXPERIENCE_PATH')
        self.mode = env.get('GRAPH_EXPERIENCE_MODE', 'learn') if configured else 'off'
        if self.mode not in ('learn', 'read_only', 'off'):
            raise ValueError('GRAPH_EXPERIENCE_MODE must be learn, read_only or off')
        self.path = Path(configured) if configured else None
        if self.path and not self.path.is_absolute():
            self.path = Path(__file__).resolve().parents[2]/self.path
        self.data = {'version': VERSION, 'rules': {}}
        if self.mode != 'off' and self.path.exists():
            stored = json.loads(self.path.read_text(encoding='utf-8'))
            if stored.get('version') != VERSION:
                raise ValueError('Unsupported graph experience version')
            for code, row in stored.get('rules', {}).items():
                if code not in RULES:
                    continue
                counts = {k: row.get(k, 0) for k in ('failures', 'validation_recoveries')}
                if any(type(n) is not int or n < 0 for n in counts.values()):
                    raise ValueError('Graph experience counters must be nonnegative integers')
                self.data['rules'][code] = {**counts, 'guidance': RULES[code]}
        self.observed = set()

    def select(self, schema):
        temporal = any(c['id'].startswith('TimeCore_') for c in schema.get('classes', []))
        identity = any((p.get('semantic_role') or '').startswith('identity_') for p in schema.get('data_properties', []))
        rows = []
        if self.mode != 'off':
            for code, row in self.data['rules'].items():
                if code not in RULES:
                    continue
                if ('temporal' in code or code == 'empty_temporal_interval') and not temporal:
                    continue
                if code == 'identity_attribute_missing' and not identity:
                    continue
                rows.append({'code': code, 'guidance': RULES[code],
                    'validation_recoveries': row.get('validation_recoveries', 0),
                    'status': 'validator_recovered' if row.get('validation_recoveries') else 'observed_failure'})
        rows.sort(key=lambda r: (-r['validation_recoveries'], r['code']))
        return {'version': VERSION, 'rules': rows[:12],
            'authority': 'Advisory only. Current Schema and original corpus override experience. No rule supplies facts or guarantees semantic correctness.'}

    def observe(self, issues):
        codes = {i['code'] if i['code'] in RULES else 'graph_validation' for i in issues}
        self.observed.update(codes)
        if self.mode == 'learn':
            for code in codes:
                row = self.data['rules'].setdefault(code,
                    {'failures': 0, 'validation_recoveries': 0, 'guidance': RULES[code]})
                row['failures'] += 1
            self.save()

    def recovered(self):
        if self.mode == 'learn':
            for code in self.observed:
                self.data['rules'][code]['validation_recoveries'] += 1
            if self.observed:
                self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix+'.tmp')
        temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.path)
