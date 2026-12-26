import json
from copy import deepcopy

import pytest

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import temporal_foundation_v6 as core
from fibo_hybridqa.model_client_v4 import collect_openai
from fibo_hybridqa.segmented_graph_v6 import (
    RepetitionError,
    SegmentClient,
    StreamGuard,
    build,
    build_whole,
    combine,
    duplicate_audit,
    segments,
    split_segment,
)


def source():
    return {'context_id': 'source', 'table': {'cells': [
        {'id': f'c{i}', 'row': i, 'column': 0, 'raw_text': f'Item{i}', 'links': []} for i in range(7)],
        'header_rows': [], 'title': 'Items'}, 'paragraphs': [
        {'id': f'p{i}', 'text': f'Passage{i}'} for i in range(5)]}


def entity(eid, label='Example', sid='p'):
    return {'id': eid, 'class_id': 'Item', 'label': label, 'evidence': [{'source_id': sid, 'quote': label}]}


def graph(entities=()):
    return {'entities': list(entities), 'object_facts': [], 'data_facts': [], 'issues': []}


@pytest.mark.parametrize('budget', [8000, 100000, 150000])
def test_segment_client_passes_configured_output_budget_and_retains_repetition_guard(budget):
    class Client:
        protocol = 'fake'

        def __init__(self):
            self.env = {'LLM_MAX_TOKENS': str(budget)}

        def complete_guarded(self, prompt, payload, *, on_text, max_tokens):
            assert max_tokens == budget
            nodes = [{**entity('e'+str(i)), 'class_id': core.POSITION} for i in range(8)]
            on_text(json.dumps(graph(nodes)))
            pytest.fail('Repeated time generation must be interrupted before completion')

    parent = Client()
    limited = SegmentClient(parent)
    with pytest.raises(RepetitionError):
        limited.complete('Build.', {})
    assert limited.env is not parent.env and parent.env == {'LLM_MAX_TOKENS': str(budget)}


def test_plan_owns_every_original_unit_once_without_splitting_rows():
    src = source()
    src['table']['cells'].append({'id': 'second_column', 'row': 0, 'column': 1, 'raw_text': 'x'})
    plan = segments(src, 2, 2)
    owned = [sid for part in plan for sid in part['owned_source_ids']]
    assert len(owned) == len(set(owned)) == len(s.source_material(src))
    assert next(p for p in plan if 'c0' in p['owned_source_ids'])['owned_source_ids'][:2] == ['c0', 'second_column']
    with pytest.raises(ValueError, match='positive'):
        segments(src, 0)


def test_stream_guard_stops_repeated_temporal_entities_before_json_finishes():
    nodes = [{**entity('e'+str(i)), 'class_id': core.POSITION} for i in range(20)]
    text = json.dumps(graph(nodes))
    guard = StreamGuard()
    with pytest.raises(RepetitionError):
        for char in text:
            guard.feed(char)
    assert guard.count == 4 and len(guard.text) < len(text)


def test_same_text_from_different_sources_is_not_automatically_deduplicated():
    nodes = [{**entity('e'+str(i), sid='p'+str(i)), 'class_id': core.POSITION} for i in range(8)]
    guard = StreamGuard()
    guard.feed(json.dumps(graph(nodes)))
    assert guard.count == 8
    assert duplicate_audit(graph(nodes))['passed']


def test_complete_page_duplicates_check_scope_instead_of_merging_by_name():
    a, b = entity('a'), entity('b')
    assert not duplicate_audit(graph([a, b]))['passed']
    value = graph([a, b])
    value['data_facts'] = [{'id': 'f'+eid, 'subject': eid, 'predicate': 'period', 'value': year,
                            'evidence': a['evidence']} for eid, year in [('a', '2001'), ('b', '2002')]]
    assert duplicate_audit(value)['passed']


def test_registry_reuse_is_explicit_and_local_ids_do_not_collide():
    part = {'id': 'Segment_001', 'owned_source_ids': ['p']}
    first = combine(graph(), graph([entity('a')]), part)
    assert first['entities'][0]['id'] == 'Segment_001_a'
    reuse = graph([first['entities'][0]])
    reuse['data_facts'] = [{'id': 'v', 'subject': 'Segment_001_a', 'predicate': 'name',
                            'value': 'Example', 'evidence': entity('a')['evidence']}]
    merged = combine(first, reuse, {**part, 'id': 'Segment_002'})
    assert len(merged['entities']) == 1 and merged['data_facts'][0]['subject'] == 'Segment_001_a'
    changed = deepcopy(reuse)
    changed['entities'][0]['label'] = 'Other'
    with pytest.raises(ValueError, match='cannot change meaning'):
        combine(first, changed, part)
    changed = deepcopy(reuse)
    changed['data_facts'][0]['evidence'][0]['source_id'] = 'other'
    with pytest.raises(ValueError, match='OWNERSHIP'):
        combine(first, changed, part)


def test_segments_share_full_source_schema_and_form_one_graph(tmp_path):
    src = source()
    sc = s.Schema.model_validate({'classes': [{'id': 'Item', 'label': 'Item', 'description': 'Item',
        'evidence': [{'source_id': 'c0', 'quote': 'Item0'}]}]}).model_dump()

    class Client:
        env, protocol = {}, 'fake'

        def __init__(self):
            self.calls = []

        def complete(self, prompt, payload):
            self.calls.append(payload)
            material = s.source_material(payload['context_source'])
            nodes = [entity('e'+str(i), material[sid], sid)
                     for i, sid in enumerate(payload['extraction_segment']['owned_source_ids'])]
            return json.dumps(graph(nodes)), {}, 'stop'

    client = Client()
    merged, key = build(client, '', {'source': src, 'schema': sc}, sc, src, {}, tmp_path,
                        s.InstanceGraph, lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    assert len(merged['entities']) == 12 and key
    assert all(call['context_source'] == src and call['schema'] == sc for call in client.calls)
    assert len(client.calls) == 4 and client.calls[-1]['accepted_entities']
    assert merged['segmented_extraction']['passed']
    assert len(list(tmp_path.rglob('receipt.json'))) == 4
    client.calls.clear()
    repeated, _ = build(client, '', {'source': src, 'schema': sc}, sc, src, {}, tmp_path,
                        s.InstanceGraph, lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    assert not client.calls
    assert all(r['loaded_revalidated'] for r in repeated['segmented_extraction']['segments'])


def test_whole_source_build_submits_all_table_and_passages_in_one_call(tmp_path, monkeypatch):
    # Isolate the one-call extraction transport contract; the separate plan and
    # omission repair integration is exercised in test_graph_coverage_v6.py.
    monkeypatch.setattr('fibo_hybridqa.graph_coverage_v6.plan', lambda *args: {'classes': []})
    src = source()
    sc = s.Schema.model_validate({'classes': [{'id': 'Item', 'label': 'Item', 'description': 'Item',
        'evidence': [{'source_id': 'c0', 'quote': 'Item0'}]}]}).model_dump()

    class Client:
        env, protocol = {'LLM_MAX_TOKENS': '150000'}, 'fake'
        calls = 0

        def complete_guarded(self, prompt, payload, *, on_text, max_tokens):
            self.calls += 1
            assert payload['source'] == src and payload['schema'] == sc
            assert payload['extraction_mode'] == 'whole_source_v2'
            assert 'extraction_segment' not in payload and max_tokens == 150000
            text = json.dumps(graph([entity('e'+str(i), value, sid)
                for i, (sid, value) in enumerate(s.source_material(src).items())]))
            on_text(text)
            return text, {}, 'stop'

    client = Client()
    accepted, key = build_whole(client, '', {'source': src, 'schema': sc}, sc, src, {}, tmp_path,
        s.InstanceGraph, lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    assert client.calls == 1 and len(accepted['entities']) == 12 and key
    assert accepted['whole_source_extraction']['automatic_splitting'] is False
    assert not list(tmp_path.rglob('split.json'))


def test_whole_source_truncation_stops_without_splitting_or_partial_acceptance(tmp_path):
    class Client:
        env, protocol, calls = {'LLM_MAX_TOKENS': '150000'}, 'fake', 0

        def complete(self, prompt, payload):
            self.calls += 1
            assert payload['source'] == source()
            return '{"entities": [', {}, 'length'

    client = Client()
    with pytest.raises(s.ModelOutputTruncatedError):
        build_whole(client, '', {}, {}, source(), {}, tmp_path, s.InstanceGraph,
                    lambda *args: pytest.fail('Incomplete output must never be expanded'))
    assert client.calls == 1 and not list(tmp_path.rglob('split.json'))


def test_whole_source_temporal_failure_retries_full_input_and_never_splits(tmp_path):
    src = {'context_id': 'x', 'table': {'cells': []}, 'paragraphs': [{'id': 'p', 'text': '2001'}]}

    class Client:
        env, protocol, calls = {}, 'fake', 0

        def complete(self, prompt, payload):
            self.calls += 1
            assert payload['source'] == src
            return json.dumps(graph([{**entity('e', '2001'), 'class_id': core.POSITION}])), {}, 'stop'

    client = Client()
    with pytest.raises(ValueError, match='whole_source_graph_validation'):
        build_whole(client, '', {}, core.seed(), src, {}, tmp_path, s.InstanceGraph,
            lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    assert client.calls == 3 and not list(tmp_path.rglob('split.json'))
    assert not any('response' in json.loads(p.read_text()) for p in tmp_path.rglob('*.json'))
    report = json.loads(next(tmp_path.rglob('validation.json')).read_text())
    assert len(report['reviews']) == 3 and not any(r['passed'] for r in report['reviews'])


def test_adaptive_splits_keep_whole_rows_and_all_units(tmp_path):
    src = source()
    sc = s.Schema.model_validate({'classes': [{'id': 'Item', 'label': 'Item', 'description': 'Item',
        'evidence': [{'source_id': 'c0', 'quote': 'Item0'}]}]}).model_dump()

    class Client:
        env, protocol = {}, 'fake'

        def complete(self, prompt, payload):
            owned = payload['extraction_segment']['owned_source_ids']
            if len(owned) > 1:
                return '{"entities": [', {}, 'length'
            material = s.source_material(src)
            return json.dumps(graph([entity('e', material[owned[0]], owned[0])])), {}, 'stop'

    merged, _ = build(Client(), '', {'source': src, 'schema': sc}, sc, src, {}, tmp_path,
        s.InstanceGraph, lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    audit = merged['segmented_extraction']
    assert audit['passed'] and audit['splits'] and len(audit['segments']) == 12
    part = segments(src)[0]
    children = split_segment(src, part)
    assert {sid for c in children for sid in c['owned_source_ids']} == set(part['owned_source_ids'])


def test_rejected_orphan_time_segment_does_not_become_a_partial_success(tmp_path):
    src = {'context_id': 'x', 'table': {'cells': []}, 'paragraphs': [{'id': 'p', 'text': '2001'}]}

    class Client:
        env, protocol = {}, 'fake'

        def complete(self, prompt, payload):
            return json.dumps(graph([{**entity('e', '2001'), 'class_id': core.POSITION}])), {}, 'stop'

    with pytest.raises(ValueError, match='SEGMENT_FAILED.*time roles'):
        build(Client(), '', {'source': src}, core.seed(), src, {}, tmp_path, s.InstanceGraph,
              lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    assert not list(tmp_path.rglob('receipt.json'))
    assert list(tmp_path.rglob('failure_01.json'))


def test_reused_entity_adds_new_source_evidence_without_mutating_previous_segment():
    first = combine(graph(), graph([entity('a')]), {'id': 'A', 'owned_source_ids': ['p']})
    reused = deepcopy(first['entities'][0])
    reused['evidence'].append({'source_id': 'p2', 'quote': 'Example'})
    merged = combine(first, graph([reused]), {'id': 'B', 'owned_source_ids': ['p2']})
    assert {ev['source_id'] for ev in merged['entities'][0]['evidence']} == {'p', 'p2'}
    assert {ev['source_id'] for ev in first['entities'][0]['evidence']} == {'p'}


def test_segment_retries_invalid_temporal_status_instead_of_accepting_it(tmp_path):
    from fibo_hybridqa import schema_policy_v6 as policy
    text = 'Item is currently assigned.'
    src = {'context_id': 'x', 'table': {'cells': []}, 'paragraphs': [{'id': 'p', 'text': text}]}
    ev = [{'source_id': 'p', 'quote': text}]
    sc = core.seed()
    sc['classes'] += [{'id': cid, 'label': cid, 'description': cid, 'evidence': ev,
                      'parents': parents} for cid, parents in [('Item', []), ('Assignment', [core.RECORD])]]
    sc['object_properties'].append({'id': 'subject', 'label': 'Subject', 'description': 'Subject',
        'domain': 'Assignment', 'range': 'Item', 'semantic_role': 'assignment_subject', 'evidence': ev})
    sc = policy.check_schema(sc, {'p': text})

    class Client:
        env, protocol, calls = {}, 'fake', 0

        def complete(self, prompt, payload):
            self.calls += 1
            if self.calls > 1:
                assert 'Unknown source-relative temporal status' in payload['validation_feedback']
            page = graph([{**entity('item'), 'evidence': ev},
                          {**entity('record'), 'class_id': 'Assignment', 'evidence': ev}])
            page['object_facts'] = [{'id': 'o', 'subject': 'record', 'predicate': 'subject', 'object': 'item', 'evidence': ev}]
            page['data_facts'] = [{'id': 'd', 'subject': 'record', 'predicate': core.STATUS,
                'value': 'plan' if self.calls == 1 else 'current_at_source', 'evidence': ev}]
            return json.dumps(page), {}, 'stop'

    client = Client()
    accepted, _ = build(client, '', {'source': src}, sc, src, {}, tmp_path, s.InstanceGraph,
        lambda raw, src, sc, ctx: s.check_graph(raw, sc, s.source_material(src)))
    assert client.calls == 2 and core.audit(sc, accepted)['passed']


def test_openai_stream_calls_guard_before_returning_complete_response():
    frames = ['data: '+json.dumps({'choices': [{'index': 0, 'delta': {'content': 'part'}}]}), '']

    def fail(_):
        raise RepetitionError('stop')

    with pytest.raises(RepetitionError):
        collect_openai(frames, fail)
