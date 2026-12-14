from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.bridge_plan_v6 import check_targets, prefer_candidate, validate_targets
from fibo_hybridqa.bridge_audit_v6 import bridge_audit
from fibo_hybridqa.matrix_metrics_v6 import matrix_metrics

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import run_test_arms_v6 as runner
import report_test_arms_v6 as report


def row(arm, n, em):
    return dict(arm=arm, n=n, question_id=str(n), metrics=dict(em=em, f1=em),
                abstained=False, turns=1, errors=[])


def test_common_denominator_and_no_phantom_wins():
    a, b = 'direct', 'ext_both'
    results = [row(a, 1, 1), row(a, 2, 1), row(a, 3, 0), row(b, 1, 1)]
    stats, pairs = matrix_metrics([1, 2, 3], [a, b], results, {(b, 2): 'skipped', (b, 3): 'error'})
    assert stats[b]['em'] == 1/3 and stats[b]['conditional']['em'] == 1
    pair = pairs['direct vs ext_both']
    assert pair['common'] == [1] and pair['only_left'] == [] and pair['excluded'] == [2, 3]
    assert pair['mean_delta']['em'] == 0
    partial, _ = matrix_metrics([1, 2, 3], [a, b], results, {})
    assert partial[b]['em'] is None and partial[b]['missing']['pending'] == [2, 3]
    assert a in partial


@pytest.mark.parametrize('bad', [row('a', 1, 1), row('b', 2, 1), row('b', 1, 2),
                                 {**row('b', 1, 1), 'question_id': 'wrong'}])
def test_invalid_pairs(bad):
    with pytest.raises(ValueError):
        matrix_metrics([1], ['a', 'b'], [row('a', 1, 0), bad], {})


def test_error_only_summary_and_resume(tmp_path, monkeypatch):
    save = runner.s.save
    save(tmp_path/'manifest.json', dict(indices=[1], question_ids={'1': '1'}, evaluation_version=2))
    folder = tmp_path/'answers/direct/001'
    save(folder/'error.json', {'arm': 'direct', 'n': 1})
    start = dict(requests=0, failed=0, seconds=0, usage={})
    monkeypatch.setattr(runner, 'cost', lambda: dict(requests=1, failed=2, seconds=3, usage={'t': 10}))
    for _ in range(2):
        runner.record_cost(tmp_path, 'direct', start)
    summary = runner.summarize(tmp_path)
    assert summary['per_arm']['direct']['em'] == 0
    assert summary['cost'] == dict(requests=2, failed=4, seconds=6, usage={'t': 20})
    save(folder/'result.json', row('direct', 1, 1))
    assert runner.summarize(tmp_path)['per_arm']['direct']['em'] == 1
    save(tmp_path/'manifest.json', {})
    with pytest.raises(ValueError):
        runner.summarize(tmp_path)


def example():
    source = dict(context_id='ctx', table=dict(header_rows=[0], cells=[
        dict(id='c', row=1, column=0, links=['wiki'], raw_text='A')]),
        paragraphs=[dict(id='p', kind='linked_passage', wiki_id='wiki', linked_cells=['c'],
                         text='A plays at Blue Park.')])
    target = dict(cell='c', passage='p', quote='plays at Blue Park', predicate='venue',
                  anchor_role='subject')
    graph = dict(entities=[dict(id='team', evidence=[dict(source_id='c', quote='A')]),
                           dict(id='stadium', evidence=[])], data_facts=[],
                 object_facts=[dict(id='f', subject='team', predicate='venue', object='stadium',
                                    evidence=[dict(source_id='p', quote='A plays at Blue Park.')])])
    return source, graph, target


def test_direction_quote_and_link_integrity():
    source, graph, target = example()
    schema = dict(object_properties=[dict(id='venue')], data_properties=[])
    assert validate_targets([target], source, schema)
    for change in [dict(cell='wrong'), dict(quote='another venue'), dict(predicate='typo')]:
        with pytest.raises(ValueError):
            validate_targets([{**target, **change}], source, schema)
    assert bridge_audit(source, graph)['counts'] == {'shared_endpoint': 1}
    assert check_targets([target], source, graph)[0]['matched_ids'] == ['f']
    assert not check_targets([{**target, 'anchor_role': 'object'}], source, graph)[0]['matched_ids']
    graph['object_facts'][0]['evidence'][0]['quote'] = 'invented plays at Blue Park'
    assert bridge_audit(source, graph)['counts'] == {'no_passage_fact': 1}


@pytest.mark.parametrize('mode', ['repeat', 'focus', 'audit', 'failure'])
def test_optional_trial(tmp_path, monkeypatch, mode):
    source, graph, target = example()
    state = dict(graph={**graph, 'object_facts': []}, schema={}, ledger=[], events=[],
                 coverage={'verdict': 'pass'})
    original = deepcopy(state)
    def build(client, prompt, data, *args):
        if mode == 'failure':
            raise ValueError('unavailable')
        assert mode != 'audit'
        assert ('extraction_targets' in data) == (mode == 'focus')
        assert target['quote'] not in prompt
        return graph, 'key', {}
    monkeypatch.setattr(runner.d, 'build_graph', build)
    monkeypatch.setattr('fibo_hybridqa.extraction_coverage_v6.audit',
                        lambda *a, **kw: {'verdict': 'pass'})
    result = runner.bridge_trial(None, tmp_path, state, source, [target],
                                 'focus' if mode == 'failure' else mode)
    assert 'extraction_targets' not in source
    assert result['attempted'] == (mode != 'audit')
    if mode in ('repeat', 'focus'):
        assert result['accepted'] and state['graph'] == graph
        assert not prefer_candidate(result['before'], result['after'], original['graph'], graph,
                                    original['coverage'], {'verdict': 'fail'})
    else:
        assert not result['accepted'] and state == original


def test_matrix_runner_no_network(tmp_path, monkeypatch):
    h = tmp_path/'holdout'
    for name, data in [('schema', {}), ('functions', [])]:
        runner.s.save(h/f'{name}_frozen.json', data)
    inputs = ({'ctx': {'table': {'cells': []}, 'paragraphs': []}},
              [dict(id='1', context_id='ctx')], {'1': {'answer_text': 'abc'}}, {})
    for module in (report, runner):
        monkeypatch.setattr(module, 'load_inputs', lambda split, **kwargs: inputs)
    monkeypatch.setattr(runner, 'role_environment', lambda role: {'OPENAI_MODEL': 'fixture'})
    monkeypatch.setattr(runner, 'observe_requests', lambda: None)
    monkeypatch.setattr(runner, 'PREPARED', tmp_path)
    runner.s.save(tmp_path/'selection_manifest.json', {})
    def direct(*args):
        r = row('direct', 1, 1)
        runner.s.save(tmp_path/'run/answers/direct/001/result.json', r)
        return r
    monkeypatch.setattr(runner, 'direct_arm', direct)
    args = ['runner', '--output', str(tmp_path/'run'), '--holdout', str(h),
            '--indices', '1', '--stage', 'direct']
    monkeypatch.setattr(sys, 'argv', args)
    runner.main()
    monkeypatch.setattr(runner, 'direct_arm', lambda *args: pytest.fail('duplicate request'))
    runner.main()
    monkeypatch.setattr(sys, 'argv', args[:3])
    report.main()
    assert '100.00%' in (tmp_path/'run/report_zh.md').read_text('utf8')
    monkeypatch.setattr(sys, 'argv', args + ['--ledger'])
    with pytest.raises(SystemExit, match='Protocol changed'):
        runner.main()


def test_paired_trials_reuse_identical_parent(tmp_path, monkeypatch):
    source, graph, target = example()
    base = dict(classes=[], object_properties=[dict(id='venue')], data_properties=[])
    state = dict(graph={**graph, 'object_facts': []}, schema=base, events=[], ledger=[],
                 constants=[], patch={k+'_upsert': [] for k in base},
                 units={}, coverage={'verdict': 'pass', 'reasons': []})
    parent = tmp_path/'parent'
    folder = parent/'inputs/extended/001'
    plan = {'indices': [1], 'bridge_mode': 'audit'}
    runner.s.save(parent/'manifest.json', plan)
    runner.save_extended(None, folder, state, source, base, [], False, [target], 'audit')
    hashes = runner.parent_inventory(parent, {**plan, 'bridge_mode': 'focus'})['files']['1']
    monkeypatch.setattr(runner.d, 'build_graph', lambda *args: (graph, 'key', {}))
    monkeypatch.setattr('fibo_hybridqa.extraction_coverage_v6.audit',
                        lambda *a, **kw: {'verdict': 'pass', 'reasons': []})
    for mode in ('repeat', 'focus'):
        result = runner.paired_build(None, tmp_path/mode, folder, hashes, source, base, mode)
        assert result['graph_sha256'] == runner.s.digest(graph)
        trial = runner.read(tmp_path/mode/'bridge_trial.json')
        assert trial['initial_graph_sha256'] == runner.s.digest(state['graph'])
        assert trial['accepted']
    runner.s.save(folder/'ledger.json', {})
    with pytest.raises(ValueError, match='Parent artifact'):
        runner.paired_build(None, tmp_path/'bad', folder, hashes, source, base, 'focus')


def test_lineage_rejects_cross_run_comparison(tmp_path):
    from audit_replay_lineage_v6 import compare
    save = runner.s.save
    train, replay = tmp_path/'train', tmp_path/'replay'
    save(replay/'manifest.json', dict(functions_sha256=runner.s.digest([]),
                                      schema_sha256=runner.s.digest({})))
    save(replay/'functions_frozen.json', [])
    save(replay/'schema_frozen.json', {})
    save(train/'functions_final.json', [{'id': 'another-kernel'}])
    with pytest.raises(ValueError, match='training library'):
        compare(train, replay)


def test_binding_hint_is_exact_unique_supported_and_not_executed():
    from fibo_hybridqa.paper_function_agent_v6 import binding_hints
    results = {'result1': {'fact_ids': ['fact'], 'value': ['Bandari']}}
    assert binding_hints({'club': 'Bandari'}, results) == {'club': {'$result': 'result1', 'path': [0]}}
    assert not binding_hints({'club': 'Band'}, results)
    results['result2'] = results['result1']
    assert not binding_hints({'club': 'Bandari'}, results)
    results['result1']['fact_ids'] = []
    assert not binding_hints({'club': 'Bandari'}, results)


def test_skips_only_count_after_failed_build(tmp_path):
    runner.s.save(tmp_path/'manifest.json', dict(indices=[1], question_ids={'1': '1'}, evaluation_version=2))
    folder = tmp_path/'answers/ext_both/001'
    runner.s.save(folder/'skipped.json', {'arm': 'ext_both', 'n': 1})
    def summary():
        return runner.summarize(tmp_path)['per_arm']['ext_both']
    assert summary()['em'] is None
    inputs = tmp_path/'inputs/extended/001'
    runner.s.save(inputs/'build_error.json', {})
    assert summary()['em'] == 0
    runner.s.save(inputs/'build.json', {})
    assert summary()['em'] is None


def test_page_normalization_equates_table_and_link():
    from prepare_disjoint_dev_v6 import page_id
    assert page_id('https://en.wikipedia.org/wiki/A_B#History') == page_id('/wiki/a%20b')
    with pytest.raises(ValueError):
        page_id('unknown')


def test_target_requires_entity_citation_not_just_row_neighbor():
    source, graph, target = example()
    graph['object_facts'][0]['evidence'].append(dict(source_id='c', quote='A'))
    assert not check_targets([{**target, 'anchor_role': 'object'}], source, graph)[0]['matched_ids']


def test_repeated_text_has_same_key_across_urls():
    from prepare_disjoint_dev_v6 import text_keys
    source, _, _ = example()
    other = deepcopy(source)
    other['paragraphs'][0].update(wiki_id='other', text='A   PLAYS at blue park.')
    assert text_keys(source) == text_keys(other)


def test_full_context_baseline_has_optional_links():
    source, _, _ = example()
    key = 'passage_to_cells_zero_based_including_headers'
    assert key not in runner.render_source(source)
    assert runner.render_source(source, True)[key] == {'p': [[1, 0]]}


def test_audit_build_and_both_children_from_cli(tmp_path, monkeypatch):
    source, graph, target = example()
    base = dict(classes=[], object_properties=[dict(id='venue')], data_properties=[], constraints=[])
    h = tmp_path/'holdout'
    for name, data in [('schema', base), ('functions', [])]:
        runner.s.save(h/f'{name}_frozen.json', data)
    inputs = ({'ctx': source}, [dict(id='1', context_id='ctx', question='Where?')], {}, {})
    monkeypatch.setattr(runner, 'load_inputs', lambda *args, **kw: inputs)
    monkeypatch.setattr(runner, 'role_environment', lambda role: {'OPENAI_MODEL': 'fixture'})
    monkeypatch.setattr(runner, 'observe_requests', lambda: None)
    monkeypatch.setattr(runner, 'ModelClient', lambda env: type('Stub', (), {'close': lambda self: None})())
    monkeypatch.setattr(runner, 'PREPARED', tmp_path)
    runner.s.save(tmp_path/'selection_manifest.json', {})
    monkeypatch.setattr(runner.d, 'sampled_source', lambda src: src)
    monkeypatch.setattr(runner, 'repeated_date_clauses', lambda *args: [])
    import run_column_ledger_patch_v6 as patches
    monkeypatch.setattr(patches, 'build_validator', lambda *args: lambda value: {
        'schema': base, 'ledger': [], 'report': {}, 'constants': [], 'events': [],
        'patch': {k+'_upsert': [] for k in base}})
    def invoke(client, prompt, payload, model, validator, cache):
        assert 'gold' not in payload
        proposal = model(rationale='A grounded test patch', repeated_events=[], passage_targets=[target])
        return validator(proposal.model_dump()), 'fixture'
    monkeypatch.setattr(runner.s, 'invoke', invoke)
    def build(client, prompt, data, schema, cache):
        initial = {**graph, 'object_facts': []}
        return (graph if 'extraction_targets' in data else initial), 'fixture', {}
    monkeypatch.setattr(runner.d, 'build_graph', build)
    monkeypatch.setattr('fibo_hybridqa.extraction_coverage_v6.audit',
                        lambda *a, **kw: {'verdict': 'pass', 'reasons': []})
    for mode in ('audit', 'repeat', 'focus'):
        args = ['runner', '--output', str(tmp_path/mode), '--holdout', str(h),
                '--indices', '1', '--stage', 'build', '--conditions', 'extended',
                '--ledger', '--bridge-mode', mode]
        if mode != 'audit':
            args.extend(['--bridge-parent', str(tmp_path/'audit')])
        monkeypatch.setattr(sys, 'argv', args)
        runner.main()
        trial = runner.read(tmp_path/mode/'inputs/extended/001/bridge_trial.json')
        assert trial['accepted'] == (mode == 'focus')
