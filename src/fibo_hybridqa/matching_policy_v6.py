"""Text matching at the v6 boundary; preserve all original facts and ambiguity."""
from copy import deepcopy
import unicodedata
import re


def canonical_text(value):
    return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold()


def catalog(*, include_bindings=False):
    from .operator_contracts import catalog as base_catalog
    value = base_catalog(include_bindings=include_bindings)
    value['lookup_entities']['arguments']['properties']['min_score']['default'] = 0.8
    value['lookup_entities']['matching_policy'] = 'Exact normalized label, then exact single name key, then fuzzy with default min_score 0.8. Keep all ties. Explicit thresholds are honored.'
    value['filter_categorical']['matching_policy'] = 'String equality ignores Unicode compatibility, whitespace and letter case; original fact values are preserved. Numeric/boolean comparisons are unchanged.'
    return value


def prepare_matching(operator, arguments, adapted, schema=None):
    args = deepcopy(arguments)
    from .grounding_v6 import canonical_date, country_code
    properties = {p['id']: p for p in (schema or {}).get('data_properties', [])}
    if operator == 'lookup_entities':
        for field, value in args.get('property_filters', {}).items():
            if properties.get(field, {}).get('datatype') == 'date':
                normalized = canonical_date(value)
                if normalized is not None:args['property_filters'][field] = normalized
    if operator == 'lookup_entities' and isinstance(args.get('name_query'), str):
        query = canonical_text(args['name_query'])
        exact = []
        key_matches = []
        name_keys = {}
        for cls in (schema or {}).get('classes', []):
            paths = cls.get('primary_key') or []
            if len(paths) == 1 and len(paths[0]) == 1:
                field = paths[0][0]
                prop = properties.get(field, {})
                if (prop.get('datatype') == 'string' and prop.get('domain') == cls['id']
                        and (prop.get('semantic_role') or '').split('_')[-1] in ('name', 'label')):
                    name_keys[cls['id']] = field
        for entity in adapted['entities']:
            if args.get('entity_types') and entity['type'] not in args['entity_types']:
                continue
            if args.get('entity_ids') is not None and entity['id'] not in args['entity_ids']:
                continue
            properties = entity['properties']
            if any(properties.get(k) != v for k, v in (args.get('property_filters') or {}).items()):
                continue
            if any(entity.get('primary_key', {}).get(k, properties.get(k)) != v
                   for k, v in (args.get('primary_key') or {}).items()):
                continue
            name = properties.get('name')
            country_type = any(c['id'] in (args.get('entity_types') or []) and re.search(
                r'\b(country|nation)\b', c.get('label', c['id']), re.I)
                for c in (schema or {}).get('classes', []))
            alias = (country_type and isinstance(name,str) and country_code(args['name_query']) is not None
                     and country_code(args['name_query']) == country_code(name))
            if isinstance(name, str) and (canonical_text(name) == query or alias):
                exact.append(entity['id'])
            field = name_keys.get(entity['type'])
            value = properties.get(field)
            if field and query and isinstance(value, str) and canonical_text(value) == query:
                key_matches.append(entity['id'])
        exact = exact or key_matches
        if exact:
            args['entity_ids'] = exact  # Keep every exact match; never choose the first.
            args.pop('name_query')
        else:
            args.setdefault('min_score', 0.8)
    if operator == 'filter_categorical':
        items = args['entities']
        items = items.get('entities', []) if isinstance(items, dict) else items
        for condition in args['conditions']:
            requested = condition['values']
            if properties.get(condition['field'], {}).get('datatype') == 'date':
                dates = {canonical_date(v) for v in requested} - {None}
                if dates:
                    requested = list(requested) + [row.get('properties', row).get(condition['field'])
                        for row in items if isinstance(row.get('properties', row).get(condition['field']),str) and canonical_date(row.get('properties', row).get(condition['field'])) in dates]
                    condition['values'] = requested
            strings = {canonical_text(v) for v in requested if isinstance(v, str)}
            # Match against actual existing values; do not rewrite source data.
            values = list(requested)
            for row in items:
                value = row.get('properties', row).get(condition['field'])
                if isinstance(value, str) and canonical_text(value) in strings and value not in values:
                    values.append(value)
            condition['values'] = values
    return args
