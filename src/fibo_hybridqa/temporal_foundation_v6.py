"""Immutable native temporal vocabulary and source-grounded connection checks.

This is a small project vocabulary, not an import of the full OWL-Time ontology.
System definition evidence is trusted ONLY while validating the Schema. Instance
evidence must still come from the supplied corpus.
"""
import re
from collections import defaultdict
from copy import deepcopy
from typing import Literal

from . import sequential_schema_v4 as s

VERSION = 'temporal-foundation-v1'
PREFIX = 'TimeCore_'
SOURCE_ID = 'system:temporal-foundation:v1'
SOURCE_TEXT = 'Project temporal foundation v1: trusted system vocabulary; not corpus evidence.'
RECORD = PREFIX+'QualifiedFact'
POSITION = PREFIX+'TemporalPosition'
INTERVAL = PREFIX+'TemporalInterval'
AT = PREFIX+'validAt'
DURING = PREFIX+'validDuring'
BEGIN = PREFIX+'beginning'
END = PREFIX+'end'
RAW = PREFIX+'rawText'
VALUE = PREFIX+'normalizedValue'
PRECISION = PREFIX+'precision'
MODIFIER = PREFIX+'modifier'
STATUS = PREFIX+'status'
TEXT = PREFIX+'timeText'
ROLE_PREFIX = 'temporal_role:'


class TemporalBinding(s.Strict):
    requirement_id: str
    class_id: str
    kind: Literal['point', 'interval', 'status']
    property_id: str | None = None


def role_properties(schema):
    """Domain-named time roles reuse immutable value types, not a generic validity slot."""
    return {p['id']: p for p in schema['object_properties']
            if p.get('semantic_role', '').startswith(ROLE_PREFIX)}


def source_groups(source):
    """Trusted source adapter metadata: cells in one row may jointly support a fact."""
    return {c['id']: 'table_row:'+s.digest([source['context_id'], c['row']])
            for c in source['table']['cells'] if c['row'] not in source['table'].get('header_rows', [])}


def complete_evidence(schema, graph):
    """Project already validated assertion evidence; never invent values or identity links."""
    entities = {e['id']: e for e in graph['entities']}
    raw = defaultdict(list)
    for fact in graph['data_facts']:
        if fact['predicate'] == RAW:
            raw[fact['subject']].append(fact)
    roles = role_properties(schema)
    receipts = []

    def add(target, evidence, source_fact, reason):
        existing = {s.digest(ev) for ev in target['evidence']}
        for ev in evidence:
            token = s.digest(ev)
            if token not in existing:
                target['evidence'].append(deepcopy(ev))
                existing.add(token)
                receipts.append({'target_id': target['id'], 'source_fact_id': source_fact,
                                 'reason': reason, 'evidence': deepcopy(ev)})

    for edge in graph['object_facts']:
        owner = entities.get(edge['subject'])
        if owner and s.subclass(owner['class_id'], RECORD, schema) and edge['predicate'] in participant_properties(schema, owner['class_id']):
            add(owner, edge['evidence'], edge['id'], 'asserted_participant_implies_record_existence')
        if edge['predicate'] in {AT, BEGIN, END} | set(roles):
            for fact in raw[edge['object']]:
                quoted = [ev for ev in edge['evidence'] if fact['value'] in ev['quote']]
                add(fact, quoted, edge['id'], 'existing_time_text_occurs_in_asserted_edge_quote')
    return receipts


def definitions():
    def element(identifier, description, **fields):
        return dict(id=identifier, label=identifier.removeprefix(PREFIX), description=description,
                    origin='system_definition', evidence=[{'source_id': SOURCE_ID, 'quote': SOURCE_TEXT}], **fields)

    def cls(identifier, description):
        return element(identifier, description, parents=[], primary_key=[], equivalent_classes=[])

    def obj(identifier, domain, target, role):
        return element(identifier, role, domain=domain, range=target, semantic_role=role,
                       equivalent_properties=[], superproperties=[], inverse_properties=[])

    def data(identifier, domain, role):
        return element(identifier, role, domain=domain, datatype='string', semantic_role=role,
                       equivalent_properties=[], superproperties=[], numeric_role='unspecified',
                       period_path=[], comparison_keys=[])

    return {
        'classes': [cls(RECORD, 'Abstract fact/relationship record with business participants; never instantiate directly.'),
                    cls(POSITION, 'Temporal expression at its stated precision, with original text and optional normalization.'),
                    cls(INTERVAL, 'A stated valid-time interval; either boundary may be unknown.')],
        'object_properties': [obj(AT, RECORD, POSITION, 'temporal_valid_at'),
                              obj(DURING, RECORD, INTERVAL, 'temporal_valid_during'),
                              obj(BEGIN, INTERVAL, POSITION, 'temporal_beginning'),
                              obj(END, INTERVAL, POSITION, 'temporal_end')],
        'data_properties': [data(RAW, POSITION, 'temporal_raw_text'),
                            data(VALUE, POSITION, 'temporal_normalized_value'),
                            data(PRECISION, POSITION, 'temporal_precision'),
                            data(MODIFIER, POSITION, 'temporal_modifier'),
                            data(STATUS, RECORD, 'temporal_status'),
                            data(TEXT, RECORD, 'temporal_binding_text')],
        'constraints': [],
    }


def manifest():
    return {'version': VERSION, 'sha256': s.digest(definitions()), 'source_id': SOURCE_ID,
            'definition_origin': 'system_definition', 'full_owl_time_import': False,
            'role_interface': 'domain-time-roles-v1'}


def active(schema):
    return any(e['id'].startswith(PREFIX) for values in schema.values() for e in values)


def seed():
    """Return fresh definitions; do not modify or migrate a historical Schema."""
    return deepcopy(definitions())


def schema_material(schema, material):
    """Validate the registry BEFORE exposing its definition document to the TBox checker."""
    canonical = {e['id']: (kind, e) for kind, values in definitions().items() for e in values}
    actual = {e['id']: (kind, e) for kind, values in schema.items() for e in values}
    if active(schema):
        for identifier, expected in canonical.items():
            if actual.get(identifier) != expected:
                raise ValueError('Temporal foundation missing or modified: '+identifier)
    for identifier, (_, item) in actual.items():
        if identifier.startswith(PREFIX) and identifier not in canonical:
            raise ValueError('Reserved temporal foundation ID: '+identifier)
        if identifier not in canonical and (item.get('origin') == 'system_definition'
                or any(ev['source_id'] == SOURCE_ID for ev in item.get('evidence', []))):
            raise ValueError('System temporal provenance cannot support a domain definition: '+identifier)
    if SOURCE_ID in material:
        raise ValueError('Corpus material collides with reserved system temporal source')
    return {**material, **({SOURCE_ID: SOURCE_TEXT} if active(schema) else {})}


def participant_properties(schema, class_id):
    """Business anchors may point out of or into a qualified record."""
    result = []
    for prop in schema['object_properties']:
        if prop['id'].startswith(PREFIX):
            continue
        for owner, other in [('domain', 'range'), ('range', 'domain')]:
            if (s.subclass(class_id, prop[owner], schema)
                    and not prop[other].startswith(PREFIX)
                    and not s.subclass(prop[other], RECORD, schema)):
                result.append(prop['id'])
    return result


def integration_report(schema, bindings=(), requirements=None, coverage=()):
    errors = []
    if not active(schema):
        return {'version': VERSION, 'enabled': False, 'passed': True, 'errors': []}
    try:
        schema_material(schema, {})
    except ValueError as exc:
        errors.append(str(exc))
    canonical_ids = {e['id'] for values in definitions().values() for e in values}
    roles = role_properties(schema)
    for kind in ('object_properties', 'data_properties'):
        for prop in schema[kind]:
            if prop['id'] in canonical_ids:
                continue
            if prop['id'] in ('nameAliasValidFrom', 'nameAliasValidTo'):
                errors.append('Legacy alias date property is not part of the temporal interface: '+prop['id'])
            if prop['domain'].startswith(PREFIX):
                errors.append('Do not extend immutable system class '+prop['domain']+' with property '+prop['id']
                              +'; remove this addition or declare it on a business class. Source citations already use evidence metadata.')
            if any(target in canonical_ids for key in ('equivalent_properties', 'superproperties', 'inverse_properties')
                   for target in prop.get(key, [])):
                errors.append('Do not extend or alias system temporal properties: '+prop['id'])
            if prop['id'] in roles:
                if (not re.fullmatch(r'temporal_role:[a-z][a-z0-9_]*', prop['semantic_role'])
                        or prop['range'] not in (POSITION, INTERVAL)
                        or prop['domain'].startswith(PREFIX)):
                    errors.append('Temporal role requires a domain owner, a named role and a foundation time range: '+prop['id'])
            elif prop.get('semantic_role', '').startswith('temporal_'):
                errors.append('Reuse foundation temporal property instead of '+prop['id'])
            if kind == 'object_properties' and prop['range'] in (POSITION, INTERVAL) and prop['id'] not in roles:
                errors.append('Reuse validAt/validDuring on a QualifiedFact subclass: '+prop['id'])
    for cls in schema['classes']:
        if cls['id'] in canonical_ids:
            continue
        if any(target in canonical_ids for target in cls.get('equivalent_classes', [])):
            errors.append('Do not equate a domain class with a system temporal class: '+cls['id'])
        if any(target in (POSITION, INTERVAL) for target in cls.get('parents', [])):
            errors.append('Reuse the concrete system temporal classes: '+cls['id'])
        if cls['id'] in ('TemporalPosition', 'TemporalInterval', 'QualifiedFact'):
            errors.append('Reuse the system temporal class instead of '+cls['id'])
        if s.subclass(cls['id'], RECORD, schema) and not participant_properties(schema, cls['id']):
            errors.append('Qualified fact class has no business participant property: '+cls['id'])
    for constraint in schema['constraints']:
        if constraint['class_id'] in canonical_ids or constraint.get('other_class') in canonical_ids:
            errors.append('Do not add constraints to system temporal classes: '+constraint['id'])
    parsed = [TemporalBinding.model_validate(b).model_dump() for b in bindings]
    ids = [b['requirement_id'] for b in parsed]
    signatures = [(b['requirement_id'], b['class_id'], b['property_id'], b['kind']) for b in parsed]
    if len(signatures) != len(set(signatures)):
        errors.append('Duplicate temporal requirement binding')
    needs = {n['id']: n for n in (requirements or {}).get('needs', [])}
    covered = {c['requirement_id'] for c in coverage if c['status'] == 'covered'}
    expected = {i for i, n in needs.items() if n.get('temporal') and i in covered}
    if expected - set(ids):
        errors.append('Missing temporal requirement bindings: '+str(sorted(expected-set(ids))))
    classes = {c['id'] for c in schema['classes']}
    binding_diagnostics = []
    for binding in parsed:
        cid = binding['class_id']
        binding_error = None
        if needs and (binding['requirement_id'] not in needs
                      or not needs[binding['requirement_id']].get('temporal')):
            errors.append('Temporal binding must reference a temporal requirement: '+binding['requirement_id'])
        if binding['property_id'] is not None:
            prop = roles.get(binding['property_id'])
            target = {'point': POSITION, 'interval': INTERVAL}.get(binding['kind'])
            if (cid not in classes or prop is None or target is None or prop['range'] != target
                    or not s.subclass(cid, prop['domain'], schema)):
                binding_error = 'Temporal binding must match an owned temporal role and its point/interval kind: '+cid
        elif cid not in classes or cid == RECORD or not s.subclass(cid, RECORD, schema):
            binding_error = 'property_id=null requires a QualifiedFact subclass; ordinary entities must bind a named role: '+cid
        if binding_error:
            errors.append(binding_error)
            binding_diagnostics.append({'binding': binding,
                'requirement': needs.get(binding['requirement_id'], {}).get('description', ''),
                'owned_named_roles': [{'property_id': p['id'], 'range': p['range'],
                    'meaning': p.get('description', p['semantic_role'])} for p in roles.values()
                    if cid in classes and s.subclass(cid, p['domain'], schema)],
                'repair': 'Set property_id to a declared role matching BOTH this requirement meaning '
                    'and point/interval kind. A role for another business date is not a substitute '
                    'merely because its datatype matches. If no role expresses this need, add an '
                    'evidence-backed named role in the Schema proposal or mark that requirement '
                    'unsupported with a reason. property_id=null selects only inherited validity/status '
                    'on a QualifiedFact subclass with participants; do not turn an ordinary entity '
                    'into a QualifiedFact solely to satisfy this fallback.'})
        if cid in classes and s.subclass(cid, RECORD, schema) and not participant_properties(schema, cid):
            errors.append('Temporal requirement lacks a business anchor: '+cid)
    return {'version': VERSION, 'enabled': True, 'passed': not errors,
            'errors': errors, 'bindings': parsed, 'binding_diagnostics': binding_diagnostics,
            'semantics_verified': False}


class TemporalSchemaIntegrationError(ValueError):
    def __init__(self, report):
        self.feedback = {'stage': 'temporal_schema_integration', 'errors': report['errors'],
                         'binding_diagnostics': report.get('binding_diagnostics', [])}
        super().__init__('Temporal Schema integration: '+'; '.join(report['errors']))


def require_integration(schema, bindings=(), requirements=None, coverage=()):
    report = integration_report(schema, bindings, requirements, coverage)
    if not report['passed']:
        raise TemporalSchemaIntegrationError(report)
    return report


def audit(schema, graph, material=None):
    """Check connections and evidence compatibility; never repair or infer a time."""
    if not active(schema):
        return {'version': VERSION, 'enabled': False, 'passed': True, 'errors': []}
    from .temporal_profile_v6 import audit as value_audit

    errors = []

    def error(code, identifier, message):
        errors.append({'code': code, 'item_id': identifier, 'message': message})

    for message in integration_report(schema)['errors']:
        error('temporal_schema_invalid', VERSION, message)

    entities = {e['id']: e for e in graph['entities']}
    roles = role_properties(schema)
    for rejected in graph.get('quarantined', []):
        item = rejected.get('item', {})
        if (item.get('predicate', '').startswith(PREFIX) or item.get('predicate') in roles
                or item.get('class_id', '') in (RECORD, POSITION, INTERVAL)
                or s.subclass(item.get('class_id', ''), RECORD, schema)
                or any(ev['source_id'] == SOURCE_ID for ev in item.get('evidence', []))):
            error('quarantined_temporal_material', item.get('id', 'unknown'),
                  'Rejected temporal items cannot disappear from the temporal quality gate.')
    objects, data = defaultdict(list), defaultdict(list)
    for fact in graph['object_facts']:
        objects[(fact['subject'], fact['predicate'])].append(fact)
    for fact in graph['data_facts']:
        data[(fact['subject'], fact['predicate'])].append(fact)
    positions = {i for i, e in entities.items() if s.subclass(e['class_id'], POSITION, schema)}
    intervals = {i for i, e in entities.items() if s.subclass(e['class_id'], INTERVAL, schema)}
    records = {i for i, e in entities.items() if s.subclass(e['class_id'], RECORD, schema)}
    for i in records:
        if entities[i]['class_id'] == RECORD:
            error('abstract_temporal_record', i, 'Instantiate a domain-specific fact subclass.')
    reached_positions, reached_intervals = set(), set()

    def sources(item):
        groups = graph.get('temporal_source_groups', {})
        return {groups.get(e['source_id'], 'unit:'+e['source_id']) for e in item.get('evidence', [])
                if e['source_id'] != SOURCE_ID}

    for item in [*entities.values(), *graph['object_facts'], *graph['data_facts']]:
        if any(ev['source_id'] == SOURCE_ID for ev in item.get('evidence', [])):
            error('system_evidence_in_instance', item['id'], 'Instance evidence must come from the corpus.')
    for i in positions:
        raw = data[(i, RAW)]
        if len(raw) != 1:
            error('temporal_raw_text_required', i, 'A time position needs exactly one original temporal expression.')
    for (subject, predicate), facts in data.items():
        if predicate in (RAW, VALUE, PRECISION, MODIFIER, STATUS, TEXT) and len(facts) > 1:
            error('temporal_single_value', subject, 'Separate distinct scoped temporal values instead of conflating them.')
        if predicate in (RAW, TEXT):
            for fact in facts:
                if not any(fact['value'] in ev['quote'] for ev in fact.get('evidence', [])):
                    error('temporal_text_not_quoted', fact['id'], 'Temporal text must be a substring of its evidence quote.')
    for i in intervals:
        bounds = objects[(i, BEGIN)] + objects[(i, END)]
        if not bounds:
            error('empty_temporal_interval', i, 'At least one stated boundary is needed; missing opposite boundary remains unknown.')
        for predicate in (BEGIN, END):
            if len(objects[(i, predicate)]) > 1:
                error('multiple_temporal_boundaries', i, 'Use one position per stated boundary.')
        for bound in bounds:
            if bound['object'] not in positions:
                error('temporal_endpoint_type', bound['id'], 'Interval boundaries must reference temporal positions.')
        def exact_boundary(predicate, interval_id=i):
            edges = objects[(interval_id, predicate)]
            if len(edges) != 1:
                return None
            target = edges[0]['object']
            norm, grain, mod = (data[(target, p)] for p in (VALUE, PRECISION, MODIFIER))
            if (len(norm) == len(grain) == 1 and grain[0]['value'] in ('year', 'month', 'day')
                    and (not mod or len(mod) == 1 and mod[0]['value'] == 'NONE')):
                return norm[0]['value'], grain[0]['value']
            return None

        beginning, end = exact_boundary(BEGIN), exact_boundary(END)
        if beginning and end and beginning[1] == end[1] and beginning[0] > end[0]:
            error('reversed_temporal_interval', i, 'Start is after end at the same unmodified precision.')
    role_owners = {f['subject'] for f in graph['object_facts'] if f['predicate'] in roles}
    for i in records | role_owners:
        if i not in entities:
            error('temporal_role_owner', i, 'Temporal role requires an existing business owner.')
            continue
        anchor_ids = set(participant_properties(schema, entities[i]['class_id']))
        anchors = [f for f in graph['object_facts'] if f['predicate'] in anchor_ids
                   and i in (f['subject'], f['object'])]
        if i in records and not anchors:
            error('temporal_record_without_participant', i, 'Qualified record has no actual business participant edge.')
        anchor_sources = sources(entities[i])
        if i in records:
            anchor_sources &= {sid for f in anchors for sid in sources(f)}
        attached = objects[(i, AT)] + objects[(i, DURING)]
        if data[(i, TEXT)] and not attached:
            error('temporal_text_without_connection', i, 'A stated valid-time expression requires validAt or validDuring.')
        role_edges = [f for pid in roles for f in objects[(i, pid)]]
        linked_raw = []
        for edge in attached + role_edges:
            target = edge['object']
            endpoints = []
            prop = roles.get(edge['predicate'])
            if prop and not s.subclass(entities[i]['class_id'], prop['domain'], schema):
                error('temporal_role_owner', edge['id'], 'Time role is not declared on this owner class.')
            expected = prop['range'] if prop else POSITION if edge['predicate'] == AT else INTERVAL
            if expected == POSITION and target in positions:
                reached_positions.add(target)
                endpoints = [(target, [edge])]
            elif expected == INTERVAL and target in intervals:
                reached_intervals.add(target)
                endpoints = [(f['object'], [edge, f]) for predicate in (BEGIN, END)
                             for f in objects[(target, predicate)] if f['object'] in positions]
                reached_positions.update(p for p, _ in endpoints)
            else:
                error('temporal_endpoint_type', edge['id'], 'Temporal edge has an unknown or incompatible target.')
            for position, path in endpoints:
                for raw in data[(position, RAW)]:
                    if not prop:
                        linked_raw.append(raw['value'])
                    shared = anchor_sources & sources(raw)
                    for path_edge in path:
                        shared &= sources(path_edge)
                    if not shared:
                        error('temporal_provenance_mismatch', i,
                              'Owner, participant, time and connecting edges lack a common paragraph or trusted table row.')
        for text in data[(i, TEXT)]:
            if attached and (not linked_raw or any(raw not in text['value'] for raw in linked_raw)):
                error('temporal_binding_text_mismatch', i, 'Every attached time expression must occur in the record time text.')
        for status in data[(i, STATUS)]:
            if not sources(status) & anchor_sources:
                error('temporal_status_provenance', status['id'], 'Status is not grounded in the record/participant source.')
    for i in positions - reached_positions:
        error('orphan_temporal_position', i, 'Time position is not reachable from a business owner and declared role.')
    for i in intervals - reached_intervals:
        error('orphan_temporal_interval', i, 'Interval is not attached to a business owner and declared role.')
    from .schema_policy_v6 import graph_constraint_issues
    temporal_constraints = {c['id']: c for c in schema['constraints']
                            if c['kind'] in ('max_cardinality', 'exact_cardinality')
                            and c.get('property_id') in {AT, DURING, *roles}}
    for issue in graph_constraint_issues(schema, graph):
        constraint = temporal_constraints.get(issue['constraint_id'])
        if constraint is None:
            continue
        found = issue['found_distinct_values']
        # Only upper bounds belong in local temporal acceptance. Later chunks
        # may add values; lower bounds remain graph completeness diagnostics.
        if found < constraint['count']:
            continue
        errors.append({'code': 'temporal_role_cardinality', 'item_id': issue['entity_id'],
                       'constraint_id': constraint['id'], 'property_id': constraint['property_id'],
                       'kind': constraint['kind'], 'expected_count': constraint['count'],
                       'found_distinct_values': found,
                       'message': 'Temporal property cardinality violates an explicit business Schema constraint.'})
    formatted = value_audit(schema, graph)
    errors.extend({'code': 'temporal_value_invalid', **row} for row in formatted['errors'])
    if material is not None:
        for item in [*entities.values(), *graph['object_facts'], *graph['data_facts']]:
            try:
                s.check_evidence(item.get('evidence', []), material)
            except ValueError as exc:
                error('temporal_corpus_evidence_invalid', item['id'], str(exc))
    return {'version': VERSION, 'enabled': True, 'passed': not errors, 'errors': errors,
            'position_count': len(positions), 'interval_count': len(intervals), 'record_count': len(records),
            'role_property_count': len(roles), 'role_owner_count': len(role_owners),
            'explicit_temporal_upper_bound_count': len(temporal_constraints),
            'orphan_position_count': len(positions-reached_positions),
            'orphan_interval_count': len(intervals-reached_intervals),
            'semantics_verified': False, 'source_coverage_verified': False,
            'interpretation': 'Structural/evidence compatibility only; a shared paragraph or table row does not prove semantic attachment.'}
