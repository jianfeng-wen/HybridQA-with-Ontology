"""Seven-arm test-time experiment, stage by stage and resumable.

Arms = Schema condition (frozen base vs question-guided extension) x tool access
(frozen function library / function library + operator programs / operator
programs only), plus a direct-answer floor with no Schema, graph or tools.

Every arm reuses the same frozen kernel (Schema base + function library) and the
current build/agent prompts, so the only variable across arms is the arm itself.
Nothing is written into historical experiment directories.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import threading
import time
from typing import Any, Literal


from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.event_scope_v6 import repeated_date_clauses, split_scoped_events
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, role_environment, score, sha
import evaluate_schema_coverage_gate_v6 as gate
import run_event_overlay_v6 as overlay
import run_hybridqa_function_v6 as d

HOLDOUT = ROOT / 'outputs/schema_generalization_full35_test15_seed20261210_v1/holdout'
DIRECT_PROMPT = ROOT / 'prompts/direct_answer_v6.md'
TURNS = 8
ARMS = {
    'ext_both': ('extended', 'hybrid'),
    'ext_functions': ('extended', 'frozen'),
    'ext_operators': ('extended', 'operators'),
    'frozen_both': ('frozen', 'hybrid'),
    'frozen_functions': ('frozen', 'frozen'),
    'frozen_operators': ('frozen', 'operators'),
    'direct': (None, None),
}
LOCK = threading.Lock()
COST = {'requests': 0, 'failed': 0, 'seconds': 0.0, 'usage': {}}


class DirectAnswer(s.Strict):
    answerable: bool
    kind: Literal['text', 'list', 'numeric'] = 'text'
    value: Any = None


def observe_requests():
    base = ModelClient.complete

    def complete(self, system, value):
        started = time.monotonic()
        try:
            text, usage, finish = base(self, system, value)
        except Exception:
            with LOCK:
                COST['failed'] += 1
            raise
        with LOCK:
            COST['requests'] += 1
            COST['seconds'] = round(COST['seconds'] + time.monotonic() - started, 3)
            for key, number in (usage or {}).items():
                if isinstance(number, int):
                    COST['usage'][key] = COST['usage'].get(key, 0) + number
        return text, usage, finish
    ModelClient.complete = complete


def cost():
    with LOCK:
        return {'requests': COST['requests'], 'failed': COST['failed'],
                'seconds': COST['seconds'], 'usage': dict(COST['usage'])}


def abstained_metrics(kind):
    return {'em': 0.0, 'f1': 0.0, 'reference_kind': 'hybridqa', 'answer': None,
            'abstained': True, 'score_kind': kind}


def render_source(source):
    """Full table in row order plus every linked passage, for the direct arm."""
    rows = {}
    for cell in source['table']['cells']:
        rows.setdefault(cell['row'], {})[cell['column']] = cell['raw_text']
    header_rows = set(source['table'].get('header_rows', []))
    lines = []
    for row in sorted(rows):
        cells = [rows[row][column] for column in sorted(rows[row])]
        prefix = 'H:' if row in header_rows else ''
        lines.append(prefix + ' | '.join(text.replace('\n', ' ') for text in cells))
    paragraphs = ['['+p['id']+'] '+p['text'] for p in source['paragraphs']]
    return {'title': source['table'].get('title'), 'table': '\n'.join(lines),
            'passages': '\n\n'.join(paragraphs),
            'table_rows': len(rows) - len(header_rows), 'passages_count': len(paragraphs)}


def build_condition(client, n, question, source, material, base, condition, output):
    """One Schema condition for one question: freeze base or extend it, then rebuild the graph."""
    folder = output / 'inputs' / condition / f'{n:03d}'
    folder.mkdir(parents=True, exist_ok=True)
    sample = d.sampled_source(source)
    cache = folder / 'cache'
    events = []
    if condition == 'frozen':
        schema = deepcopy(base)
    else:
        clauses = repeated_date_clauses(question['question'], source)
        recovery = read(folder / 'recovery.json') if (folder / 'recovery.json').exists() else None
        patch, key = gate.patch_once(client, question['question'], source, material, sample, base,
                                     cache, clauses, recovery['feedback'] if recovery else None)
        events = patch['repeated_events']
        clean = {group: values for group, values in patch.items() if group != 'repeated_events'}
        schema = d.policy.patch_schema(base, clean, material, sample)
        s.save(folder / 'patch.json', {'patch': clean, 'repeated_events': events,
                                       'request_key': key, 'scope_triggers': clauses})
        if not d.schema_logic(schema, folder / 'logic'):
            raise ValueError('OWL logic rejected the extended Schema at ' + str(n))
    s.save(folder / 'schema.json', schema)
    # An empty patch means the two Schema conditions are the same input: reuse the
    # frozen graph instead of paying for a second stochastic build of the same thing.
    frozen_folder = output / 'inputs' / 'frozen' / f'{n:03d}'
    reuse = (condition == 'extended' and s.digest(schema) == s.digest(base)
             and (frozen_folder / 'graph.json').exists())
    if reuse:
        graph = read(frozen_folder / 'graph.json')
        units = read(frozen_folder / 'units.json') if (frozen_folder / 'units.json').exists() else {}
    else:
        graph, _, units = d.build_graph(client, overlay.build_prompt(d.prompts()), source, schema,
                                        cache / 'build')
        if events:
            graph = split_scoped_events(graph, events, source)
    s.save(folder / 'graph.json', graph)
    s.save(folder / 'units.json', units)
    added = None
    if condition != 'frozen':
        patch = read(folder / 'patch.json')['patch']
        known = {group: {element['id'] for element in base.get(group, [])}
                 for group in ('classes', 'object_properties', 'data_properties')}
        added = {group: sum(1 for element in patch[group + '_upsert']
                            if element['id'] not in known[group]) for group in known}
    row = {'condition': condition, 'schema_sha256': s.digest(schema), 'graph_sha256': s.digest(graph),
           'entities': len(graph['entities']),
           'facts': len(graph['data_facts']) + len(graph['object_facts']),
           'reused_frozen_graph': bool(reuse), 'added': added}
    s.save(folder / 'build.json', row)
    return row


def build_extended_ledger(client, n, question, source, material, base, output, retries=1):
    """Extended condition with the column/literal ledger, build audit and one repair."""
    import run_column_ledger_patch_v6 as patch_driver
    import run_overlay_ledger_v6 as ledger_flow
    from fibo_hybridqa.column_ledger_patch_v6 import LedgerPatch
    from fibo_hybridqa.extraction_coverage_v6 import audit
    folder = output / 'inputs' / 'extended' / f'{n:03d}'
    folder.mkdir(parents=True, exist_ok=True)
    sample = d.sampled_source(source)
    clauses = repeated_date_clauses(question['question'], source)
    cache = folder / 'cache'
    ledger_text = ledger_flow.LEDGER_PROMPT.read_text(encoding='utf-8')
    prompt = overlay.patch_prompt(d.prompts()) + '\n\n' + ledger_text
    validator = patch_driver.build_validator(base, material, sample, source, clauses,
                                             question['question'])
    payload = {'previous_schema': base, 'sampled_source': sample,
               'question': question['question'], 'required_event_evidence': clauses}
    attempts, coverage, final = [], None, None
    for attempt in range(retries + 1):
        text = prompt if attempt == 0 else prompt + (
            '\n\nThe build audit of the previous attempt found these gaps. Keep every decision '
            'that already works and fix them:\n' + ledger_flow.gap_feedback(coverage))
        value, key = s.invoke(client, text, payload, LedgerPatch, validator,
                              cache / f'attempt{attempt}')
        schema, events = value['schema'], value['events']
        frozen_folder = output / 'inputs' / 'frozen' / f'{n:03d}'
        reuse = (s.digest(schema) == s.digest(base)
                 and (frozen_folder / 'graph.json').exists())
        if reuse:
            graph = read(frozen_folder / 'graph.json')
            units = read(frozen_folder / 'units.json') if (frozen_folder / 'units.json').exists() else {}
        else:
            graph, _key, units = d.build_graph(client, overlay.build_prompt(d.prompts()), source,
                                               schema, cache / f'attempt{attempt}' / 'build')
            if events:
                graph = split_scoped_events(graph, events, source)
        coverage = audit(schema, source, graph, ledger=value['ledger'])
        attempts.append({'attempt': attempt, 'request_key': key, 'ledger': value['ledger'],
                         'constant_ledger': value['constants'],
                         'ledger_report': value['report'],
                         'verdict': coverage['verdict'], 'reasons': coverage['reasons']})
        final = {'schema': schema, 'graph': graph, 'units': units, 'events': events,
                 'patch': value['patch'], 'ledger': value['ledger'],
                 'constants': value['constants'], 'coverage': coverage}
        if coverage['verdict'] != 'fail':
            break
    s.save(folder / 'schema.json', final['schema'])
    s.save(folder / 'graph.json', final['graph'])
    s.save(folder / 'units.json', final['units'])
    s.save(folder / 'patch.json', {'patch': final['patch'], 'repeated_events': final['events']})
    s.save(folder / 'ledger.json', {'column_ledger': final['ledger'],
                                    'constant_ledger': final['constants']})
    s.save(folder / 'coverage.json', final['coverage'])
    s.save(folder / 'attempts.json', attempts)
    known = {group: {element['id'] for element in base.get(group, [])}
             for group in ('classes', 'object_properties', 'data_properties')}
    row = {'condition': 'extended', 'schema_sha256': s.digest(final['schema']),
           'graph_sha256': s.digest(final['graph']),
           'entities': len(final['graph']['entities']),
           'facts': len(final['graph']['data_facts']) + len(final['graph']['object_facts']),
           'reused_frozen_graph': bool(reuse), 'attempts': len(attempts),
           'audit_verdict': final['coverage']['verdict'],
           'audit_reasons': final['coverage']['reasons'],
           'added': {group: sum(1 for element in final['patch'][group + '_upsert']
                                if element['id'] not in known[group]) for group in known}}
    s.save(folder / 'build.json', row)
    return row


def answer_arm(arm, n, question, gold, metric, functions, output):
    """One agent arm on one question, reusing the built Schema/Graph of its condition."""
    condition, mode = ARMS[arm]
    folder = output / 'inputs' / condition / f'{n:03d}'
    if not (folder / 'schema.json').exists() or not (folder / 'graph.json').exists():
        return {'arm': arm, 'n': n, 'question_id': question['id'], 'condition': condition, 'mode': mode,
                'status': 'skipped_input_missing', 'metrics': abstained_metrics('input_missing'),
                'turns': 0, 'abstained': True, 'reason': 'input_missing', 'tools': [], 'errors': []}
    schema = read(folder / 'schema.json')
    graph = read(folder / 'graph.json')
    before = (s.digest(schema), s.digest(graph), s.digest(functions))
    target = output / 'answers' / arm / f'{n:03d}'
    target.mkdir(parents=True, exist_ok=True)
    client = ModelClient(role_environment('main'))
    try:
        trace = run_agent(client, d.prompts()['agent'], question['question'], deepcopy(schema),
                          deepcopy(graph), target / 'cache', max_turns=TURNS,
                          functions=deepcopy(functions), mode=mode, neighborhood=True)
    finally:
        client.close()
    if before != (s.digest(schema), s.digest(graph), s.digest(functions)):
        raise RuntimeError('Frozen S/F/G changed during ' + arm + ' at ' + str(n))
    s.save(target / 'trace.json', trace)
    metrics = score(trace, gold[question['id']], metric)
    result = {'arm': arm, 'n': n, 'question_id': question['id'], 'condition': condition, 'mode': mode,
              'status': 'answered',
              'metrics': metrics, 'turns': len(trace.get('events', [])),
              'abstained': bool(trace.get('abstained')), 'reason': trace.get('reason'),
              'tools': [event['action']['action'] for event in trace.get('events', [])],
              'errors': [event['observation']['error'] for event in trace.get('events', [])
                         if isinstance(event.get('observation'), dict) and 'error' in event['observation']],
              'schema_sha256': before[0], 'graph_sha256': before[1]}
    s.save(target / 'result.json', result)
    return result


def direct_arm(n, question, source, gold, metric, output):
    """Floor baseline: question plus the full source, no Schema, graph or tools."""
    target = output / 'answers' / 'direct' / f'{n:03d}'
    target.mkdir(parents=True, exist_ok=True)
    client = ModelClient(role_environment('main'))
    try:
        payload = {'question': question['question'], **render_source(source)}
        value, key = s.invoke(client, DIRECT_PROMPT.read_text(encoding='utf-8'), payload,
                              DirectAnswer, lambda v: v, target / 'cache')
    finally:
        client.close()
    answer = None
    if value['answerable'] and value['value'] not in (None, '', []):
        answer = {'kind': value['kind'], 'value': deepcopy(value['value'])}
    trace = {'events': [], 'answer': answer, 'abstained': answer is None,
             'support': [], 'reason': None if answer else 'model_reported_not_answerable'}
    s.save(target / 'trace.json', trace)
    result = {'arm': 'direct', 'n': n, 'question_id': question['id'], 'condition': None, 'mode': None,
              'metrics': score(trace, gold[question['id']], metric), 'turns': 1,
              'abstained': answer is None, 'reason': trace['reason'], 'tools': ['direct'],
              'errors': [], 'request_key': key}
    s.save(target / 'result.json', result)
    return result


def manifest(output, split, indices, functions, base, holdout=None):
    protocol = d.inference_protocol()
    return {'experiment': 'seven-arm test-time matrix',
            'split': split, 'indices': indices, 'turns': TURNS,
            'agent_settings': {'mode_per_arm': {arm: list(value) for arm, value in ARMS.items()},
                               'neighborhood': True, 'max_turns': TURNS},
            'schema_conditions': {'frozen': 'frozen base Schema, graph rebuilt with the current build prompt',
                                  'extended': 'question-guided additive patch, then graph rebuilt the same way'},
            'kernel': {'schema_sha256': s.digest(base), 'functions_sha256': s.digest(functions),
                       'source': str(holdout or HOLDOUT),
                       'note': 'Kernel produced by the earlier training run; current runtime reproduces all '
                               '57 stored training probes unchanged (work/verify_training_kernel.py).'},
            'code_sha256': protocol['code_sha256'], 'prompts': protocol['prompts'],
            'direct_prompt_sha256': sha(DIRECT_PROMPT), 'runner_sha256': sha(Path(__file__)),
            'no_history_overwrite': True, 'judge_called': False, 'repair_enabled': False,
            'gold_visible_to_agents': False}


def record_cost(output, stage, started):
    """Per-stage cost delta so every arm gets its own accounting row."""
    end = cost()
    path = output / 'costs.json'
    costs = read(path) if path.exists() else {}
    costs[stage] = {'requests': end['requests'] - started['requests'],
                    'failed': end['failed'] - started['failed'],
                    'seconds': round(end['seconds'] - started['seconds'], 3),
                    'usage': {key: end['usage'].get(key, 0) - started['usage'].get(key, 0)
                              for key in end['usage']}}
    s.save(path, costs)
    return costs


def summarize(output):
    summary_path = output / 'summary.json'
    arms = sorted(ARMS)
    rows = []
    skipped = []
    for arm in arms:
        for path in sorted((output / 'answers' / arm).glob('*/result.json')):
            rows.append(read(path))
        for path in sorted((output / 'answers' / arm).glob('*/skipped.json')):
            if (path.parent / 'result.json').exists():
                continue  # the question was completed by a later repair pass
            skipped.append(read(path))
    if not rows:
        return None
    per_arm = {}
    for arm in arms:
        arm_rows = [row for row in rows if row['arm'] == arm]
        if not arm_rows:
            continue
        per_arm[arm] = {
            'questions': len(arm_rows),
            'em': sum(row['metrics']['em'] for row in arm_rows) / len(arm_rows),
            'f1': sum(row['metrics']['f1'] for row in arm_rows) / len(arm_rows),
            'em_count': int(sum(row['metrics']['em'] for row in arm_rows)),
            'abstained': sum(bool(row['abstained']) for row in arm_rows),
            'answered_wrong': sum(1 for row in arm_rows
                                  if not row['abstained'] and row['metrics']['em'] < 1),
            'turns': sum(row['turns'] for row in arm_rows),
            'errors': sum(len(row['errors']) for row in arm_rows),
            'skipped': sum(1 for row in skipped if row['arm'] == arm)}
    by_question = {}
    for row in rows:
        by_question.setdefault(row['n'], {})[row['arm']] = row['metrics']['em']
    paired = {}
    for left in arms:
        for right in arms:
            if left >= right:
                continue
            only_left = [n for n in by_question
                         if by_question[n].get(left) == 1 and by_question[n].get(right, 0) < 1]
            only_right = [n for n in by_question
                          if by_question[n].get(right) == 1 and by_question[n].get(left, 0) < 1]
            paired[f'{left} vs {right}'] = {'only_left': sorted(only_left),
                                            'only_right': sorted(only_right)}
    payload = {'status': 'completed' if all(len([r for r in rows if r['arm'] == arm]) ==
                                            len(read(output / 'manifest.json')['indices'])
                                            for arm in arms) else 'partial',
               'per_arm': per_arm,
               'per_question_em': {str(n): by_question[n] for n in sorted(by_question)},
               'paired': paired,
               'cost': cost(),
               'stage_costs': read(output / 'costs.json') if (output / 'costs.json').exists() else {},
               'skipped': sorted(skipped, key=lambda row: (row['arm'], row['n'])),
               'results': sorted(rows, key=lambda row: (row['arm'], row['n']))}
    s.save(summary_path, payload)
    return payload


def run(args):
    split = args.split
    sources, questions, gold, metric = load_inputs(split)
    holdout = args.holdout or HOLDOUT
    base = read(holdout / 'schema_frozen.json')
    functions = read(holdout / 'functions_frozen.json')
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    data = manifest(output, split, args.indices, functions, base, holdout)
    data['column_ledger'] = bool(args.ledger)
    data['ledger_retries'] = int(args.ledger_retries)
    path = output / 'manifest.json'
    if path.exists():
        old = read(path)
        ignored = ('indices', 'runner_sha256', 'runner_revisions')
        compare_new = {key: value for key, value in data.items() if key not in ignored}
        compare_old = {key: value for key, value in old.items() if key not in ignored}
        if compare_new != compare_old:
            raise SystemExit('Protocol changed; choose a new output directory')
        # The runner may gain a stage-local option between passes; keep the hashes
        # of every version that touched this directory instead of allowing silent drift.
        revisions = old.get('runner_revisions', [])
        if old.get('runner_sha256') != data['runner_sha256']:
            revisions.append({'previous_runner_sha256': old.get('runner_sha256'),
                              'new_runner_sha256': data['runner_sha256'],
                              'stage': args.stage, 'indices': sorted(args.indices)})
        data['runner_revisions'] = revisions
        data['indices'] = sorted(set(old.get('indices', [])) | set(data['indices']))
    s.save(path, data)
    observe_requests()
    train, _, _, _ = load_inputs('train')
    material_pool = {}
    for source in train.values():
        material_pool.update(s.source_material(source))

    def question_of(n):
        question = questions[n - 1]
        source = sources[question['context_id']]
        return question, source, {**material_pool, **s.source_material(source)}

    if args.stage in ('build', 'all'):
        started = cost()
        conditions = args.conditions or ['frozen', 'extended']

        def build(n):
            question, source, material = question_of(n)
            client = ModelClient(role_environment('main'))
            rows = {}
            try:
                for condition in conditions:
                    if args.ledger and condition == 'extended':
                        rows[condition] = build_extended_ledger(client, n, question, source,
                                                                 material, base, output, args.ledger_retries)
                    else:
                        rows[condition] = build_condition(client, n, question, source, material,
                                                          base, condition, output)
            finally:
                client.close()
            return rows
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [(n, pool.submit(build, n)) for n in args.indices]
            for n, future in futures:
                try:
                    row = future.result()
                    print('BUILD', n, row, flush=True)
                except Exception as exc:  # noqa: BLE001 - one question must not stop the matrix
                    s.save(output / 'inputs' / f'build_error_{n:03d}.json',
                           {'n': n, 'error_type': type(exc).__name__, 'error': str(exc)[:1600]})
                    print('BUILD_ERROR', n, type(exc).__name__, str(exc)[:200], flush=True)
        record_cost(output, 'build', started)

    if args.stage in ('answer', 'all'):
        arms = args.arms or [arm for arm in ARMS if arm != 'direct']
        for arm in arms:
            started = cost()
            def one(n):
                question, _source, _material = question_of(n)
                return answer_arm(arm, n, question, gold, metric, functions, output)
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = [(n, pool.submit(one, n)) for n in args.indices]
                for n, future in futures:
                    try:
                        row = future.result()
                        if row.get('status') == 'skipped_input_missing':
                            s.save(output / 'answers' / arm / f'{n:03d}' / 'skipped.json', row)
                            print('SKIP', arm, n, row['status'], flush=True)
                        else:
                            print('ANSWER', arm, n, row['metrics']['em'], row['metrics']['f1'],
                                  'turns', row['turns'], flush=True)
                    except Exception as exc:  # noqa: BLE001 - recorded, not scored
                        s.save(output / 'answers' / arm / f'{n:03d}' / 'error.json',
                               {'arm': arm, 'n': n, 'error_type': type(exc).__name__,
                                'error': str(exc)[:1200]})
                        print('ERROR', arm, n, type(exc).__name__, flush=True)
            record_cost(output, arm, started)
            summarize(output)

    if args.stage in ('direct', 'all'):
        started = cost()
        def direct(n):
            question, source, _material = question_of(n)
            return direct_arm(n, question, source, gold, metric, output)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [(n, pool.submit(direct, n)) for n in args.indices]
            for n, future in futures:
                try:
                    row = future.result()
                    print('DIRECT', n, row['metrics']['em'], row['metrics']['f1'], flush=True)
                except Exception as exc:  # noqa: BLE001
                    s.save(output / 'answers' / 'direct' / f'{n:03d}' / 'error.json',
                           {'arm': 'direct', 'n': n, 'error_type': type(exc).__name__,
                            'error': str(exc)[:1200]})
                    print('ERROR direct', n, type(exc).__name__, flush=True)
        record_cost(output, 'direct', started)
        summarize(output)

    return summarize(output)


def main():
    parser = argparse.ArgumentParser(description='Seven-arm test-time matrix')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--split', choices=['train', 'test'], default='test')
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    parser.add_argument('--stage', choices=['build', 'answer', 'direct', 'all', 'summary'],
                        default='all')
    parser.add_argument('--arms', nargs='+', choices=[arm for arm in ARMS], default=None)
    parser.add_argument('--conditions', nargs='+', choices=['frozen', 'extended'], default=None)
    parser.add_argument('--ledger', action='store_true',
                        help='use the column/literal ledger contract plus the build audit for the extended condition')
    parser.add_argument('--ledger-retries', type=int, default=1, dest='ledger_retries')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--holdout', type=Path, default=None,
                        help='frozen kernel directory holding schema_frozen.json and functions_frozen.json')
    args = parser.parse_args()
    if len(set(args.indices)) != len(args.indices):
        parser.error('Duplicate index')
    if not 1 <= args.workers <= 3:
        parser.error('workers must be 1..3')
    if args.stage == 'summary':
        payload = summarize(args.output)
        print('SUMMARY', {arm: (row['em_count'], round(row['em'], 3), round(row['f1'], 3),
                                row['abstained'], row['turns'])
                          for arm, row in (payload or {}).get('per_arm', {}).items()})
        return
    payload = run(args)
    print('DONE', {arm: (row['em_count'], round(row['em'], 3), round(row['f1'], 3),
                         row['abstained'], row['turns'])
                   for arm, row in (payload or {}).get('per_arm', {}).items()})
    print('COST', cost())


if __name__ == '__main__':
    main()
