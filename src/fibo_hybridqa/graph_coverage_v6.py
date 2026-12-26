"""Source-grounded Schema obligations; no query, answer or pre-existing graph."""
import re
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import Field

from . import sequential_schema_v4 as s
from .prompt_templates_v6 import load_prompt


class FactCheck(s.Strict):
    id: str
    property_id: str
    value: str | None = Field(default=None,
        description='Source-written literal for a data property, or source context/target mention for an object property; never a generated entity ID.')
    value_basis: Literal['quote', 'source_metadata'] = 'quote'
    evidence: list[s.Evidence] = Field(min_length=1)


class ClassReview(s.Strict):
    class_id: str
    status: str = Field(pattern='^(supported|no_source_evidence)$')
    reason: str = Field(min_length=1)
    checks: list[FactCheck]


class ExtractionCoveragePlan(s.Strict):
    classes: list[ClassReview]


def business_classes(schema):
    return [c for c in schema.get('classes', []) if c.get('origin') != 'system_definition'
            and not c['id'].startswith('TimeCore_')]


def normalized(value):
    text = re.sub(r'\s+', ' ', str(value)).strip().casefold()
    return re.sub(r'\s*([,.;:])\s*', r'\1', text)


def metadata_value(value, evidence, source):
    """Exact references from the cited unit, never inferred from a label."""
    entries = {item['id']: item for item in
               [*source.get('table', {}).get('cells', []), *source.get('paragraphs', [])]}
    def leaves(item):
        if isinstance(item, str):
            yield item
        elif isinstance(item, list):
            for child in item:
                yield from leaves(child)
        elif isinstance(item, dict):
            for key in ('url', 'uri', 'href', 'wiki_id', 'target'):
                if key in item:
                    yield from leaves(item[key])
    return value is not None and any(str(value) == leaf for ev in evidence
        for key in ('links', 'wiki_id', 'url', 'uri', 'href')
        for leaf in leaves(entries.get(ev['source_id'], {}).get(key)))


class CoveragePlanError(ValueError):
    def __init__(self, errors):
        self.feedback = {'stage': 'source_schema_coverage_plan', 'errors': errors,
            'instruction': 'Correct these exact checks against original source content. '
                           'Quoted values must be source-written; metadata references must match '
                           'the cited unit links/wiki_id/url/uri exactly. Do not infer links from labels. '
                           'Use value=null for a witnessed property whose semantic value is not a verbatim source value. '
                           'Do not delete supported facts or invent evidence to pass.'}
        super().__init__(str(self.feedback))


def numeric(value):
    try:
        result = Decimal(str(value).replace(',', '').strip())
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def grounded_value(value, evidence):
    if value is None:
        return True
    if not str(value).strip():
        return False
    number = numeric(value)
    for item in evidence:
        if number is None and normalized(value) in normalized(item['quote']):
            return True
        if number is not None and any(numeric(token) == number for token in
                re.findall(r'[-+]?\d[\d,]*(?:\.\d+)?', item['quote'])):
            return True
    return False


def validate_plan(value, schema, source):
    value = ExtractionCoveragePlan.model_validate(value).model_dump()
    expected = {c['id'] for c in business_classes(schema)}
    actual = [r['class_id'] for r in value['classes']]
    if set(actual) != expected or len(actual) != len(set(actual)):
        raise ValueError('Review every business Schema class exactly once, including classes without source evidence')
    props = {p['id']: (kind, p) for kind in ('object_properties', 'data_properties') for p in schema[kind]}
    material = s.source_material(source)
    seen = set()
    errors = []
    for review in value['classes']:
        if bool(review['checks']) != (review['status'] == 'supported'):
            raise ValueError('Supported classes need witnessed checks; no_source_evidence classes must have none')
        for check in review['checks']:
            if check['id'] in seen:
                raise ValueError('Coverage check IDs must be unique')
            seen.add(check['id'])
            s.repair_evidence_spacing([check], material)
            s.check_evidence(check['evidence'], material)
            kind, prop = props.get(check['property_id'], (None, {}))
            if kind is None or not s.subclass(review['class_id'], prop['domain'], schema):
                raise ValueError('Coverage property must belong to the reviewed class, including inheritance')
            if prop.get('datatype') in ('decimal', 'integer') and check['value'] is not None and numeric(check['value']) is None:
                errors.append({'check_id': check['id'], 'class_id': review['class_id'],
                    'property_id': check['property_id'], 'value': check['value'],
                    'message': 'Use only the reported numeric magnitude, without unit text or conversions.'})
            if grounded_value(check['value'], check['evidence']):
                check['value_basis'] = 'quote'
            elif metadata_value(check['value'], check['evidence'], source):
                check['value_basis'] = 'source_metadata'
            else:
                errors.append({'check_id': check['id'], 'class_id': review['class_id'],
                    'property_id': check['property_id'], 'value': check['value'],
                    'evidence': check['evidence'],
                    'message': 'Value is absent from both its original quotation and the cited source unit metadata.'})
    if errors:
        raise CoveragePlanError(errors)
    return value


def plan(client, schema, source, cache):
    if not business_classes(schema):
        return {'classes': [], 'request_key': None}
    try:
        value, key = s.invoke(client, load_prompt('graph_coverage'),
            {'source': source, 'schema': schema, 'review_class_ids': [c['id'] for c in business_classes(schema)]},
            ExtractionCoveragePlan, lambda v: validate_plan(v, schema, source), cache/'coverage_plan')
    except (ValueError, RuntimeError) as exc:
        result = {'classes': [], 'request_key': None, 'status': 'unavailable',
                  'diagnostic': str(exc)[:2000], 'blocking': False}
        s.save(cache/'coverage_plan.json', result)
        return result
    result = {**value, 'request_key': key}
    s.save(cache/'coverage_plan.json', result)
    return result


def shared_evidence(expected, actual):
    return any(a['source_id'] == b['source_id'] and
               (normalized(a['quote']) in normalized(b['quote']) or
                normalized(b['quote']) in normalized(a['quote']))
               for a in expected for b in actual if a['quote'].strip() and b['quote'].strip())


def assess(coverage, graph, schema):
    if coverage.get('status') == 'unavailable':
        return {'version': 'source-schema-coverage-v1', 'passed': False, 'check_count': 0,
            'passed_count': 0, 'checks': [], 'semantic_completeness_verified': False,
            'issues': [{'code': 'coverage_plan_unavailable', 'message': coverage['diagnostic'], 'blocking': False}]}
    entities = {e['id']: e for e in graph['entities']}
    data_ids = {p['id'] for p in schema['data_properties']}
    receipts, issues = [], []
    for review in coverage['classes']:
        for check in review['checks']:
            group = 'data_facts' if check['property_id'] in data_ids else 'object_facts'
            matches = []
            for fact in graph[group]:
                subject = entities.get(fact['subject'])
                if not subject or not s.subclass(subject['class_id'], review['class_id'], schema):
                    continue
                if fact['predicate'] != check['property_id'] or not shared_evidence(check['evidence'], fact['evidence']):
                    continue
                if group == 'data_facts' and check['value'] is not None:
                    actual, wanted = numeric(fact['value']), numeric(check['value'])
                    if not (actual is not None and wanted is not None and actual == wanted
                            or normalized(fact['value']) == normalized(check['value'])):
                        continue
                matches.append(fact['id'])
            receipts.append({'check_id': check['id'], 'class_id': review['class_id'],
                             'property_id': check['property_id'], 'fact_ids': matches, 'passed': bool(matches),
                             'match_kind': 'source_scoped_relation' if group == 'object_facts' else 'source_scoped_literal'})
            if not matches:
                issues.append({'code': 'source_supported_fact_missing', 'check_id': check['id'],
                    'class_id': review['class_id'], 'property_id': check['property_id'],
                    'value': check['value'], 'evidence': check['evidence'],
                    'repair': 'Re-read this quoted source in context. Instantiate the Schema-compatible '
                              'business subject/record, its supported participants and this property. '
                              'Use source units and current time routes. Preserve existing valid facts; '
                              'never invent a value or create an unrelated instance just to satisfy a class count.'})
    return {'version': 'source-schema-coverage-v1', 'passed': not issues,
            'check_count': len(receipts), 'passed_count': sum(r['passed'] for r in receipts),
            'checks': receipts, 'issues': issues, 'semantic_completeness_verified': False,
            'limitation': 'A model-generated coverage plan and witnessed matches are not a proof of exhaustive extraction.'}
