"""Bound small categorical slots to complete, field-scoped graph vocabularies."""
import json
from copy import deepcopy


MAX_VALUES = 32
MAX_CHARACTERS = 4096


def constrain_slots(function, schema, graph):
    """Return a private function copy and an auditable policy receipt; no gold."""
    result = deepcopy(function)
    properties = {p['id']: p for p in schema['data_properties']}
    fields = {}
    for step in function.get('steps', []):
        if step['operator'] != 'filter_categorical':
            continue
        for condition in step.get('arguments', {}).get('conditions', []):
            field = condition.get('field')
            if not isinstance(field, str) or properties.get(field, {}).get('datatype') != 'string':
                continue
            if condition.get('exclude', False):
                continue  # An excluded value need not occur in the current graph.
            for value in condition.get('values', []):
                if isinstance(value, dict) and set(value) == {'$param'}:
                    fields.setdefault(value['$param'], set()).add(field)
    receipts = []
    budget = MAX_CHARACTERS
    for parameter in result['parameters']:
        name, slot = parameter['name'], parameter.get('slot')
        if name not in fields or not slot or slot['type'] != 'string' or parameter['kind'] != 'string':
            continue
        field_values = {field: {f['value'] for f in graph['data_facts']
                               if f['predicate'] == field and isinstance(f['value'], str) and f['value'].strip()}
                        for field in sorted(fields[name])}
        # Never combine unrelated field vocabularies into a single candidate pool.
        if len(field_values) != 1:
            receipts.append({'parameter': name, 'fields': sorted(field_values), 'status': 'multiple_fields_unconstrained'})
            continue
        values = sorted(next(iter(field_values.values())))
        row = {'parameter': name, 'fields': sorted(field_values), 'candidate_count': len(values),
               'complete': True, 'uses_gold': False}
        size = len(json.dumps(values, ensure_ascii=False))
        if not values:
            row['status'] = 'no_observed_values'
        elif len(values) > MAX_VALUES or size > budget:
            row.update(status='vocabulary_too_large_unconstrained', complete=False)
        else:
            # Respect author-declared enums; never widen or silently replace them.
            declared = slot.get('enum')
            candidates = values if declared is None else [v for v in values if v in declared]
            if not candidates:
                row['status'] = 'declared_enum_conflicts_with_observed_values'
            else:
                slot['enum'] = candidates
                slot['description'] += (' Canonical values come from graph field(s) ' + ', '.join(sorted(field_values))
                                        + '. Map only equivalent query wording; do not select a nearest value when unsupported.')
                row.update(status='enum_applied', values=candidates)
                budget -= size
        receipts.append(row)
    return result, receipts
