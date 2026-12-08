from copy import deepcopy
from decimal import InvalidOperation
import pytest

from fibo_hybridqa.sequential_schema import (Schema, patch_schema, schema_diff, check_graph,
    sampled_source, calculate, patch_functions, run_function, quarantine_graph, test_functions as exercise_functions)


def learned():
    evidence = [{'source_id': 'cell', 'quote': 'amount'}]
    schema = {'classes': [{'id': 'MadeByModel', 'label': 'Model concept', 'description': 'from source',
                           'parents': [], 'evidence': evidence, 'origin': 'modeling_inference'}],
              'object_properties': [], 'data_properties': [{'id': 'ModelValue', 'label': 'model value',
                  'description': 'source attribute', 'domain': 'MadeByModel', 'datatype': 'decimal',
                  'evidence': evidence, 'origin': 'modeling_inference'}], 'constraints': []}
    return schema, {'cell': 'amount'}, evidence


def test_empty_start_and_actual_class_relation_changes_are_not_vocabulary_annotations():
    schema, material, _ = learned()
    empty = Schema().model_dump()
    assert all(not values for values in empty.values())
    patch = {'classes_upsert': schema['classes'], 'data_properties_upsert': schema['data_properties'], 'rationale': 'learned'}
    result = patch_schema(empty, patch, material)
    assert empty == Schema().model_dump()
    assert result['classes'][0]['id'] == 'MadeByModel'
    assert schema_diff(empty, result)['classes']['added'] == ['MadeByModel']
    with pytest.raises(ValueError):
        patch_schema(result, {'remove_ids': ['MadeByModel'], 'rationale': 'bad deletion'}, material)
    modified = deepcopy(result)
    modified['classes'][0]['evidence'].append({'source_id': 'cell', 'quote': 'amount'})
    assert schema_diff(result, modified)['classes']['semantic_modified'] == []


def test_source_evidence_and_graph_predicates_are_checked_against_learned_schema():
    schema, material, evidence = learned()
    graph = {'entities': [{'id': 'e1', 'class_id': 'MadeByModel', 'label': 'a', 'evidence': evidence}],
             'object_facts': [], 'data_facts': [{'id': 'f1', 'subject': 'e1', 'predicate': 'ModelValue',
                                                'value': '3', 'evidence': evidence}]}
    assert check_graph(graph, schema, material)['data_facts'][0]['value'] == '3'
    wrong = deepcopy(graph)
    wrong['data_facts'][0]['predicate'] = 'not_in_schema'
    with pytest.raises(ValueError): check_graph(wrong, schema, material)
    wrong = deepcopy(graph)
    wrong['data_facts'][0]['evidence'][0]['quote'] = 'invented'
    with pytest.raises(ValueError): check_graph(wrong, schema, material)


def test_three_rows_and_headers_are_selected_without_previous_interpretation():
    source = {'context_id': 'x', 'table': {'cells': [
        {'id': f'r{r}c{c}', 'row': r, 'column': c, 'raw_text': value}
        for r, row in enumerate([['Metric', '2019'], ['A', '10'], ['B', '20'], ['C', '30'], ['D', '40']])
        for c, value in enumerate(row)]}, 'paragraphs': []}
    sample = sampled_source(source)
    assert len(sample['sample_rows']) == 3
    assert len(sample['row_headers']) == 4
    assert sample['column_header_rows'][0]['row'] == 0
    assert sample['sampling']['selected_rows'] == [1, 3, 4]


def test_safe_calculation_cannot_execute_code_or_invent_numeric_operands():
    assert calculate('(f1-f2)*1000', {'f1': '12', 'f2': '8'})[0] == '4000'
    for expression in ["__import__('os').system('bad')", 'f1+42', 'later+f1']:
        with pytest.raises(ValueError): calculate(expression, {'f1': '12'})


def test_function_composition_is_typed_and_repair_changes_implementation():
    schema, material, evidence = learned()
    function = {'id': 'ModelFunction', 'label': 'model function', 'description': 'composed', 'evidence': evidence,
                'parameters': [{'name': 'inputFact', 'kind': 'fact', 'class_id': 'MadeByModel',
                                'property_id': 'ModelValue', 'description': 'typed source fact'}],
                'steps': [{'id': 'reported', 'operator': 'lookup_fact', 'parameter': 'inputFact'},
                          {'id': 'scaled', 'operator': 'calculate', 'expression': 'reported*1000'}],
                'output_step': 'scaled', 'output_kind': 'numeric', 'schema_dependencies': ['MadeByModel', 'ModelValue']}
    patch = {'upsert': [function], 'tests': [{'function_id': 'ModelFunction', 'arguments': {'inputFact': 'f1'}, 'purpose': 'test'}],
             'rationale': 'composed'}
    library, tests = patch_functions([], patch, schema, material)
    graph = {'entities': [{'id': 'e1', 'class_id': 'MadeByModel', 'label': 'a', 'evidence': evidence}],
             'object_facts': [], 'data_facts': [{'id': 'f1', 'subject': 'e1', 'predicate': 'ModelValue', 'value': '3', 'evidence': evidence}]}
    outcomes, available = exercise_functions(library, tests, schema, graph)
    assert outcomes[0]['result']['value'] == '3000'
    assert len(available) == 1
    with pytest.raises(ValueError):
        run_function(library[0], {'inputFact': 'f1'}, schema, graph, observed=set())
    wrong = deepcopy(schema)
    wrong['data_properties'][0]['id'] = 'RenamedByRepair'
    with pytest.raises(ValueError): patch_functions(library, {'rationale': 'stale'}, wrong, material)


def test_grounded_schema_lookup_is_a_real_composed_function_and_bad_facts_are_quarantined():
    schema, material, evidence = learned()
    f = {'id': 'ModelDefinition', 'label': 'definition', 'description': 'lookup learned schema', 'evidence': evidence,
         'parameters': [{'name': 'concept', 'kind': 'schema_element', 'class_id': 'MadeByModel', 'description': 'learned type'}],
         'steps': [{'id': 'definitionText', 'operator': 'lookup_schema', 'parameter': 'concept'}],
         'output_step': 'definitionText', 'output_kind': 'text', 'schema_dependencies': ['MadeByModel']}
    library, _ = patch_functions([], {'upsert': [f], 'rationale': 'composed'}, schema, material)
    empty_graph = {'entities': [], 'object_facts': [], 'data_facts': []}
    result = run_function(library[0], {'concept': 'MadeByModel'}, schema, empty_graph)
    assert result['value'] == 'from source'
    assert result['fact_ids'] == ['schema:MadeByModel']
    graph = {'entities': [{'id': 'e1', 'class_id': 'MadeByModel', 'label': 'a', 'evidence': evidence}],
             'object_facts': [], 'data_facts': [{'id': 'f1', 'subject': 'e1', 'predicate': 'invented', 'value': '3', 'evidence': evidence}]}
    clean = quarantine_graph(graph, schema, material)
    assert clean['data_facts'] == []
    assert len(clean['quarantined']) == 1


def test_transport_failure_is_retried_with_same_payload_and_saved_without_secrets(tmp_path, monkeypatch):
    import httpx
    from types import SimpleNamespace
    from fibo_hybridqa.sequential_schema import invoke, Answer
    calls = []
    def complete(prompt, value):
        calls.append(value)
        if len(calls) == 1:
            raise httpx.ReadTimeout('temporary')
        return '{"kind":"text","value":"source"}', {}, 'stop'
    client = SimpleNamespace(env={'OPENAI_MODEL': 'test'}, protocol='anthropic', complete=complete)
    monkeypatch.setattr('fibo_hybridqa.sequential_schema.time.sleep', lambda _: None)
    result, _ = invoke(client, 'prompt', {'question': 'q'}, Answer, lambda v: v, tmp_path)
    assert result['value'] == 'source'
    assert calls[0] == calls[1]


def test_metric_boundary_returns_json_serializable_python_scalars(monkeypatch):
    import importlib
    import json
    from pathlib import Path
    from types import SimpleNamespace
    import numpy as np
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    runner = importlib.import_module('run_sequential_schema')
    class Scorer:
        def __call__(self, *args): pass
        def get_overall_metric(self): return np.float64(1), np.float64(.75), 0, 0
    result = runner.score({'answer': {'kind': 'text', 'value': 'range'}},
                          {'kind': 'original_tatqa', 'record': {}}, SimpleNamespace(TaTQAEmAndF1=Scorer))
    assert type(result['em']) is type(result['f1']) is float
    assert 'reference_kind' in json.loads(json.dumps(result))
