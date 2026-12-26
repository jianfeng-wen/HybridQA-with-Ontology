import json

import pytest
from test_graph_build_review_v6 import sample as temporal_sample
from test_graph_coverage_v6 import sample

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.domain_kernel_v6 import transition
from fibo_hybridqa.graph_execution_policy_v6 import advisory_review, partition
from fibo_hybridqa.graph_quality_v6 import assess_graph_quality, graph_quality_passed
from fibo_hybridqa.segmented_graph_v6 import build_whole


def test_temporal_quality_report_cannot_veto_the_execution_transition():
    source, schema, _, empty_interval, _ = temporal_sample()
    graph = s.check_graph(empty_interval, schema, s.source_material(source))
    quality = assess_graph_quality(schema, graph)
    assert not quality['passed'] and quality['execution_passed']
    graph['graph_quality'] = quality
    assert graph_quality_passed(graph)
    decision = transition(schema, [], {'schema': schema, 'functions': [], 'graph': graph, 'tests': []}, [], True)
    assert decision['schema_status'] == 'adopted' and 'graph_quality' not in decision['blockers']
    graph['graph_quality']['execution_passed'] = False
    assert 'graph_quality' in transition(schema, [],
        {'schema': schema, 'functions': [], 'graph': graph, 'tests': []}, [], True)['blockers']


def test_model_review_is_advisory_and_original_opinion_is_preserved():
    diagnosis = {'issues': [{'category': 'graph', 'description': 'Evidence scope is uncertain', 'blocking': True}]}
    result = advisory_review(diagnosis)
    assert not result['issues'][0]['blocking'] and result['issues'][0]['review_blocking']
    assert diagnosis['issues'][0]['blocking']


def test_optional_plan_failure_does_not_prevent_graph_generation(tmp_path):
    source, schema, _, graph = sample()
    graph_calls = []
    class Client:
        env, protocol = {}, 'test'
        def complete(self, prompt, payload):
            if payload['output_schema']['title'] == 'ExtractionCoveragePlan':
                raise ValueError('Optional coverage review unavailable')
            graph_calls.append(payload)
            return json.dumps(graph), {}, 'stop'
    accepted, _ = build_whole(Client(), '', {'schema': schema}, schema, source, {}, tmp_path,
        s.InstanceGraph, lambda raw, src, sc, _: s.check_graph(raw, sc, s.source_material(src)))
    assert len(graph_calls) == 1
    assert not accepted['source_schema_coverage']['passed']
    assert accepted['whole_source_extraction']['passed']
    assert accepted['whole_source_extraction']['advisory_issue_count'] == 1


@pytest.mark.parametrize('code', ['temporal_provenance_mismatch', 'orphan_temporal_position',
                                 'identity_attribute_missing', 'source_supported_fact_missing',
                                 'required_concept_path_empty'])
def test_quality_findings_are_advisory_but_broken_endpoints_still_block(code):
    blocking, advisory = partition([{'code': code}, {'code': 'unknown_entity'}])
    assert blocking == [{'code': 'unknown_entity'}] and advisory == [{'code': code}]
