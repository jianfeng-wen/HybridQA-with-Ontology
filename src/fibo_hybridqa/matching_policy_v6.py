"""Text matching at the v6 boundary; preserve all original facts and ambiguity."""
from copy import deepcopy
import unicodedata


def canonical_text(value):
    return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold()


def catalog():
    from .operator_contracts import catalog as base_catalog
    value = base_catalog()
    value['lookup_entities']['arguments']['properties']['min_score']['default'] = 0.8
    value['lookup_entities']['matching_policy'] = 'Normalized exact name matches first (all retained); otherwise fuzzy min_score defaults to 0.8. Explicit thresholds are honored.'
    value['filter_categorical']['matching_policy'] = 'String equality ignores Unicode compatibility, whitespace and letter case; original fact values are preserved. Numeric/boolean comparisons are unchanged.'
    return value


def prepare_matching(operator, arguments, adapted):
    args = deepcopy(arguments)
    if operator == 'lookup_entities' and isinstance(args.get('name_query'), str):
        query = canonical_text(args['name_query'])
        exact = []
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
            if isinstance(name, str) and canonical_text(name) == query:
                exact.append(entity['id'])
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
            strings = {canonical_text(v) for v in requested if isinstance(v, str)}
            # Match against actual existing values; do not rewrite source data.
            values = list(requested)
            for row in items:
                value = row.get('properties', row).get(condition['field'])
                if isinstance(value, str) and canonical_text(value) in strings and value not in values:
                    values.append(value)
            condition['values'] = values
    return args
