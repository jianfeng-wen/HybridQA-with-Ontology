"""Seven-arm test-time experiment, stage by stage and resumable.

Arms = Schema condition (frozen base vs question-guided extension) x tool access
(frozen function library / function library + operator programs / operator
programs only), plus a direct-answer floor with no Schema, graph or tools.

Every arm reuses the same frozen kernel (Schema base + function library) and the
current build/agent prompts, so the only variable across arms is the arm itself.
Nothing is written into historical experiment directories.
"""
import argparse
from fibo_hybridqa.matrix_metrics_v6 import matrix_metrics, sum_costs
from fibo_hybridqa.bridge_audit_v6 import bridge_audit
from fibo_hybridqa import bridge_plan_v6 as bridge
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
from experiment_data_hybridqa_v1 import PREPARED, ROOT, load_inputs, read, role_environment, score, sha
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
    if getattr(ModelClient.complete, '_cost_observer', False):
        return
    base = ModelClient.complete

    def complete(self, system, value):
        started = time.monotonic()
        try:
            text, usage, finish = base(self, system, value)
        except Exception:
            with LOCK:
                COST['failed'] += 1
                COST['seconds'] += time.monotonic() - started
            raise
        with LOCK:
            COST['requests'] += 1
            COST['seconds'] = round(COST['seconds'] + time.monotonic() - started, 3)
            for key, number in (usage or {}).items():
                if isinstance(number, int):
                    COST['usage'][key] = COST['usage'].get(key, 0) + number
        return text, usage, finish
    complete._cost_observer = True
    ModelClient.complete = complete


def cost():
    with LOCK:
        return {'requests': COST['requests'], 'failed': COST['failed'],
                'seconds': COST['seconds'], 'usage': dict(COST['usage'])}


def abstained_metrics(kind):
    return {'em': 0.0, 'f1': 0.0, 'reference_kind': 'hybridqa', 'answer': None,
            'abstained': True, 'score_kind': kind}


def render_source(source, include_links=False):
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
    payload = {'title': source['table'].get('title'), 'table': '\n'.join(lines),
               'passages': '\n\n'.join(paragraphs),
               'table_rows': len(rows) - len(header_rows), 'passages_count': len(paragraphs)}
    if include_links:
        positions = {c['id']: [c['row'], c['column']] for c in source['table']['cells']}
        payload['passage_to_cells_zero_based_including_headers'] = {
            p['id']: [positions[c] for c in p['linked_cells']]
            for p in source['paragraphs'] if p.get('kind') == 'linked_passage'}
    return payload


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
    reuse = (condition == 'extended' and not events and s.digest(schema) == s.digest(base)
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
    s.save(folder / 'bridges.json', bridge_audit(source, read(folder / 'graph.json')))
    s.save(folder / 'build.json', row)
    return row


def bridge_trial(client, folder, state, source, targets, mode):
    from fibo_hybridqa.extraction_coverage_v6 import audit
    before = bridge.check_targets(targets, source, state['graph'])
    missing = [row['target'] for row in before if not row['matched_ids']]
    result = {'mode': mode, 'before': before, 'accepted': False, 'attempted': False,
              'initial_graph_sha256': s.digest(state['graph'])}
    if not missing or mode == 'audit':
        return result
    result['attempted'] = True
    s.save(folder / 'initial.json', state)
    prompt = overlay.build_prompt(d.prompts())
    # Both controls use a fresh cache and exactly one extra build pipeline.
    # Target text stays in the data payload, never in the system instructions.
    trial_source = source
    if mode == 'focus':
        prompt += bridge.FOCUS
        trial_source = {**source, 'extraction_targets': missing}
    try:
        graph, _, units = d.build_graph(client, prompt, trial_source, state['schema'],
                                        folder / 'cache' / 'bridge_trial')
        if state['events']:
            graph = split_scoped_events(graph, state['events'], source)
        coverage = audit(state['schema'], source, graph, ledger=state['ledger'])
        after = bridge.check_targets(targets, source, graph)
        accepted = bridge.prefer_candidate(before, after, state['graph'], graph,
                                           state['coverage'], coverage)
    except Exception as exc:
        # Optional second build failures must not discard a completed control.
        return {**result, 'error_type': type(exc).__name__}
    candidate = {'graph': graph, 'units': units, 'coverage': coverage}
    s.save(folder / 'candidate.json', candidate)
    if accepted:
        state.update(candidate)
    return {**result, 'after': after, 'accepted': accepted, 'candidate_graph_sha256': s.digest(graph)}


def build_extended_ledger(client, n, question, source, material, base, output, retries=1, bridge_mode='off'):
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
    patch_type = LedgerPatch
    if bridge_mode != 'off':
        prompt += bridge.PLAN
        patch_type = bridge.BridgePatch
        validate_schema = validator

        def validator(proposal):
            targets = proposal['passage_targets']
            result = validate_schema({k: v for k, v in proposal.items() if k != 'passage_targets'})
            result['targets'] = bridge.validate_targets(targets, source, result['schema'])
            return result

    attempts, coverage, final = [], None, None
    for attempt in range(retries + 1):
        text = prompt if attempt == 0 else prompt + (
            '\n\nThe build audit of the previous attempt found these gaps. Keep every decision '
            'that already works and fix them:\n' + ledger_flow.gap_feedback(coverage))
        value, key = s.invoke(client, text, payload, patch_type, validator,
                              cache / f'attempt{attempt}')
        schema, events = value['schema'], value['events']
        if bridge_mode != 'off':
            s.save(folder / f'commitments_{attempt}.json', value['targets'])
        frozen_folder = output / 'inputs' / 'frozen' / f'{n:03d}'
        reuse = (not events and s.digest(schema) == s.digest(base)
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
    return save_extended(client, folder, final, source, base, attempts, reuse,
                         value.get('targets', []), bridge_mode)


def save_extended(client, folder, final, source, base, attempts, reuse, targets, bridge_mode):
    if bridge_mode != 'off':
        experiment = bridge_trial(client, folder, final, source, targets, bridge_mode)
        s.save(folder / 'bridge_trial.json', experiment)
        if experiment['accepted']:
            reuse = False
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
    s.save(folder / 'bridges.json', bridge_audit(source, read(folder / 'graph.json')))
    s.save(folder / 'build.json', row)
    return row


def parent_inventory(parent, data):
    plan = read(parent / 'manifest.json')
    expected = {**data, 'bridge_mode': 'audit'}
    if expected != plan:
        raise SystemExit('Paired trials require an audit parent with the same cohort and protocol')
    inventory = {}
    for n in plan['indices']:
        folder = parent / 'inputs' / 'extended' / f'{n:03d}'
        if not (folder / 'build.json').exists():
            if not (folder / 'build_error.json').exists():
                raise SystemExit(f'Audit parent has pending build {n}')
            inventory[str(n)] = None
            continue
        inventory[str(n)] = {name: sha(folder / name) for name in
                             ('graph.json', 'schema.json', 'units.json', 'build.json', 'ledger.json',
                              'coverage.json', 'patch.json', 'bridge_trial.json', 'attempts.json')}
    return {'manifest_sha256': sha(parent / 'manifest.json'), 'files': inventory}


def paired_build(client, folder, parent, hashes, source, base, mode):
    if hashes is None:
        raise ValueError('Shared audit build failed')
    artifacts = {}
    for name, expected in hashes.items():
        if sha(parent / name) != expected:
            raise ValueError(f'Parent artifact changed: {name}')
        artifacts[name] = read(parent / name)
    build = artifacts['build.json']
    for kind in ('schema', 'graph'):
        if s.digest(artifacts[kind + '.json']) != build[kind + '_sha256']:
            raise ValueError('Invalid parent ' + kind)
    state = {key: artifacts[key + '.json'] for key in ('graph', 'schema', 'units', 'coverage')}
    state.update(events=artifacts['patch.json']['repeated_events'], patch=artifacts['patch.json']['patch'],
                 ledger=artifacts['ledger.json']['column_ledger'],
                 constants=artifacts['ledger.json']['constant_ledger'])
    before = artifacts['bridge_trial.json']['before']
    targets = bridge.validate_targets([r['target'] for r in before], source, state['schema'])
    if bridge.check_targets(targets, source, state['graph']) != before:
        raise ValueError('Parent commitments do not reproduce')
    return save_extended(client, folder, state, source, base, artifacts['attempts.json'],
                         build['reused_frozen_graph'], targets, mode)


def answer_arm(arm, n, question, gold, metric, functions, output, suggest_bindings=False):
    """One agent arm on one question, reusing the built Schema/Graph of its condition."""
    condition, mode = ARMS[arm]
    folder = output / 'inputs' / condition / f'{n:03d}'
    if not (folder / 'build.json').exists():
        return {'arm': arm, 'n': n, 'question_id': question['id'], 'condition': condition, 'mode': mode,
                'status': 'skipped_input_missing', 'metrics': abstained_metrics('input_missing'),
                'turns': 0, 'abstained': True, 'reason': 'input_missing', 'tools': [], 'errors': []}
    schema = read(folder / 'schema.json')
    graph = read(folder / 'graph.json')
    before = (s.digest(schema), s.digest(graph), s.digest(functions))
    build = read(folder / 'build.json')
    if before[:2] != (build['schema_sha256'], build['graph_sha256']):
        raise ValueError('Modified build artifacts')
    target = output / 'answers' / arm / f'{n:03d}'
    target.mkdir(parents=True, exist_ok=True)
    client = ModelClient(role_environment('main'))
    try:
        trace = run_agent(client, d.prompts()['agent'], question['question'], deepcopy(schema),
                          deepcopy(graph), target / 'cache', max_turns=TURNS,
                          functions=deepcopy(functions), mode=mode, neighborhood=True,
                          suggest_bindings=suggest_bindings)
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


def direct_arm(n, question, source, gold, metric, output, include_links=False):
    """Floor baseline: question plus the full source, no Schema, graph or tools."""
    target = output / 'answers' / 'direct' / f'{n:03d}'
    target.mkdir(parents=True, exist_ok=True)
    client = ModelClient(role_environment('main'))
    try:
        payload = {'question': question['question'], **render_source(source, include_links)}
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
                       'note': 'Frozen files identified by digest. Probe compatibility is not assumed.'},
            'evaluation_version': 2,
            'source_snapshot': s.digest({
                str(file.relative_to(ROOT)): sha(file)
                for directory, suffix in [('scripts', '*.py'), ('src/fibo_hybridqa', '*.py'),
                                          ('prompts', '*.md')]
                for file in sorted((ROOT / directory).rglob(suffix))}),
            'selection_sha256': sha(PREPARED / 'selection_manifest.json'),
            'code_sha256': protocol['code_sha256'], 'prompts': protocol['prompts'],
            'direct_prompt_sha256': sha(DIRECT_PROMPT), 'runner_sha256': sha(Path(__file__)),
            'no_history_overwrite': True, 'judge_called': False, 'training_repair_enabled': False,
            'gold_visible_to_agents': False}


def record_cost(output, stage, started):
    """Per-stage cost delta so every arm gets its own accounting row."""
    end = cost()
    path = output / 'costs.json'
    costs = read(path) if path.exists() else {}
    delta = {'requests': end['requests'] - started['requests'],
             'failed': end['failed'] - started['failed'],
             'seconds': round(end['seconds'] - started['seconds'], 3),
             'usage': {key: end['usage'].get(key, 0) - started['usage'].get(key, 0)
                       for key in end['usage']}}
    costs[stage] = sum_costs([costs[stage], delta]) if stage in costs else delta
    s.save(path, costs)
    return costs


def summarize(output):
    summary_path = output / 'summary.json'
    plan = read(output / 'manifest.json')
    if plan.get('evaluation_version') != 2:
        raise ValueError('Historical runs are read-only. Use a new experiment directory.')
    indices = plan['indices']
    rows, skipped, missing = [], [], {}
    by_question = {str(n): {} for n in indices}
    for arm in ARMS:
        for n in indices:
            folder = output / 'answers' / arm / f'{n:03d}'
            for name in ('result', 'error', 'skipped'):
                path = folder / (name + '.json')
                if not path.exists():
                    continue
                row = read(path)
                if (row['arm'], row['n']) != (arm, n):
                    raise ValueError(f'Result path mismatch: {path}')
                if name == 'result':
                    if row['question_id'] != plan['question_ids'][str(n)]:
                        raise ValueError(f'Question mismatch: {path}')
                    rows.append(row)
                    by_question[str(n)][arm] = row['metrics']['em']
                else:
                    if name == 'skipped':
                        inputs = output / 'inputs' / ARMS[arm][0] / f'{n:03d}'
                        if (inputs / 'build.json').exists() or not (inputs / 'build_error.json').exists():
                            missing[arm, n] = 'pending'
                            break
                        skipped.append(row)
                    missing[arm, n] = name
                break
    per_arm, paired = matrix_metrics(indices, ARMS, rows, missing)
    costs = read(output / 'costs.json') if (output / 'costs.json').exists() else {}
    payload = {'status': 'completed' if len(rows) == len(indices) * len(ARMS) else 'partial',
               'evaluation_version': 2, 'per_arm': per_arm, 'per_question_em': by_question,
               'paired': paired, 'cost': sum_costs(costs.values()), 'stage_costs': costs,
               'skipped': skipped, 'results': rows}
    s.save(summary_path, payload)
    return payload


def run(args):
    split = args.split
    sources, questions, gold, metric = load_inputs(split, prepared=args.prepared)
    if args.indices is None:
        args.indices = list(range(1, len(questions) + 1)) if args.prepared else list(range(1, 16))
    holdout = args.holdout or HOLDOUT
    base = read(holdout / 'schema_frozen.json')
    functions = read(holdout / 'functions_frozen.json')
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    data = manifest(output, split, args.indices, functions, base, holdout)
    frozen_path = holdout / 'manifest.json'
    frozen_manifest = read(frozen_path) if frozen_path.exists() else {}
    for key in ('schema_sha256', 'functions_sha256'):
        if key in frozen_manifest and frozen_manifest[key] != data['kernel'][key]:
            raise ValueError('Frozen kernel digest mismatch: ' + key)
    data['kernel']['release_status'] = frozen_manifest.get('release_status', 'unverified')
    data['kernel']['freeze_blockers'] = frozen_manifest.get('freeze_blockers', [])
    data['transfer_cohort'] = str(args.prepared.resolve()) if args.prepared else None
    if args.prepared:
        data['selection_sha256'] = sha(args.prepared/'selection_manifest.json')
    data['direct_links'] = args.direct_links
    data['suggest_bindings'] = args.suggest_bindings
    data['bridge_mode'] = args.bridge_mode
    data['column_ledger'] = bool(args.ledger)
    data['ledger_retries'] = int(args.ledger_retries)
    if not args.indices or any(not 1 <= n <= len(questions) for n in args.indices):
        raise SystemExit('Question index outside split')
    env = role_environment('main')
    data['model'] = {k: env.get(k) for k in ('OPENAI_MODEL', 'LLM_PROTOCOL', 'LLM_MAX_TOKENS',
                                             'LLM_THINKING', 'LLM_TRANSPORT_ATTEMPTS')}
    data['endpoint_sha256'] = s.digest(env.get('OPENAI_BASE_URL'))
    data['question_ids'] = {str(n): questions[n-1]['id'] for n in args.indices}
    path = output / 'manifest.json'
    if path.exists():
        old = read(path)
        if not set(args.indices).issubset(old['indices']):
            raise SystemExit('Cohort expansion requires a new output directory')
        data['indices'] = old['indices']
        data['question_ids'] = {str(n): questions[n-1]['id'] for n in old['indices']}
    if args.bridge_parent:
        data['parent'] = parent_inventory(args.bridge_parent, data)
    if path.exists():
        if old != data:
            raise SystemExit('Protocol changed; choose a new output directory')
    else:
        if any(output.iterdir()):
            raise SystemExit('Refusing to mix runs in a nonempty directory')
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

    if args.stage == 'build' or (args.stage == 'all' and args.arms != ['direct']):
        started = cost()
        conditions = ['extended'] if args.bridge_parent else args.conditions or ['frozen', 'extended']

        def build(n, condition):
            question, source, material = question_of(n)
            relative = Path('inputs') / condition / f'{n:03d}'
            if (output / relative / 'build.json').exists():
                return 'already completed'
            client = ModelClient(role_environment('main'))
            try:
                if args.bridge_parent:
                    return paired_build(client, output / relative, args.bridge_parent / relative,
                                        data['parent']['files'][str(n)], source, base, args.bridge_mode)
                if args.ledger and condition == 'extended':
                    return build_extended_ledger(client, n, question, source, material, base, output,
                                                 args.ledger_retries, args.bridge_mode)
                return build_condition(client, n, question, source, material, base, condition, output)
            finally:
                client.close()

        # Finish frozen first for reuse. A frozen failure must not suppress the extended run.
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for condition in ('frozen', 'extended'):
                if condition not in conditions:
                    continue
                futures = [(n, pool.submit(build, n, condition)) for n in args.indices]
                for n, future in futures:
                    try:
                        print('BUILD', condition, n, future.result(), flush=True)
                    except Exception as exc:
                        s.save(output / 'inputs' / condition / f'{n:03d}' / 'build_error.json',
                               {'n': n, 'error_type': type(exc).__name__, 'error': str(exc)[:1600]})
                        print('BUILD_ERROR', condition, n, type(exc).__name__, flush=True)
        record_cost(output, 'build', started)

    if args.stage in ('answer', 'all'):
        arms = [arm for arm in (args.arms or ARMS) if arm != 'direct']
        for arm in arms:
            started = cost()
            def one(n):
                saved = output / 'answers' / arm / f'{n:03d}' / 'result.json'
                if saved.exists():
                    return read(saved)
                question, _source, _material = question_of(n)
                return answer_arm(arm, n, question, gold, metric, functions, output, args.suggest_bindings)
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

    if args.stage == 'direct' or (args.stage == 'all' and (not args.arms or 'direct' in args.arms)):
        started = cost()
        def direct(n):
            saved = output / 'answers' / 'direct' / f'{n:03d}' / 'result.json'
            if saved.exists():
                return read(saved)
            question, source, _material = question_of(n)
            return direct_arm(n, question, source, gold, metric, output, args.direct_links)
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
    parser.add_argument('--prepared', type=Path, help='reserved transfer cohort (test only, defaults to all its questions)')
    parser.add_argument('--indices', type=int, nargs='+')
    parser.add_argument('--stage', choices=['build', 'answer', 'direct', 'all', 'summary'],
                        default='all')
    parser.add_argument('--arms', nargs='+', choices=[arm for arm in ARMS], default=None)
    parser.add_argument('--conditions', nargs='+', choices=['frozen', 'extended'], default=None)
    parser.add_argument('--direct-links', action='store_true',
                        help='expose cell to passage coordinates in the full-context baseline')
    parser.add_argument('--suggest-bindings', action='store_true',
                        help='suggest unambiguous observed references on ARGUMENT_SOURCE errors')
    parser.add_argument('--bridge-parent', type=Path, help='completed audit run for repeat or focus')
    parser.add_argument('--bridge-mode', choices=['off', 'audit', 'repeat', 'focus'], default='off',
                        help='extended ledger only: precommit passage targets, optionally rebuild once')
    parser.add_argument('--ledger', action='store_true',
                        help='use the column/literal ledger contract plus the build audit for the extended condition')
    parser.add_argument('--ledger-retries', type=int, default=1, dest='ledger_retries')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--holdout', type=Path, default=None,
                        help='frozen kernel directory holding schema_frozen.json and functions_frozen.json')
    args = parser.parse_args()
    if args.arms and len(set(args.arms)) != len(args.arms):
        parser.error('Duplicate arm')
    if args.indices and len(set(args.indices)) != len(args.indices):
        parser.error('Duplicate index')
    if bool(args.bridge_parent) != (args.bridge_mode in ('repeat', 'focus')):
        parser.error('repeat and focus require --bridge-parent; other modes do not accept it')
    if args.bridge_parent:
        if args.output.resolve().is_relative_to(args.bridge_parent.resolve()):
            parser.error('Use a fresh directory outside the audit run')
        if args.conditions and args.conditions != ['extended']:
            parser.error('Paired trials reuse extended inputs only')
        args.arms = args.arms or [arm for arm in ARMS if arm.startswith('ext_')]
        if args.stage == 'direct' or any(not a.startswith('ext_') for a in args.arms):
            parser.error('Paired trials only run extended arms')
    if args.bridge_mode != 'off' and not args.ledger:
        parser.error('--bridge-mode requires --ledger')
    if args.ledger_retries < 0:
        parser.error('Negative retry count')
    if args.stage == 'answer' and args.arms and 'direct' in args.arms:
        parser.error('Use --stage direct for the direct arm')
    if not 1 <= args.workers <= 3:
        parser.error('workers must be 1..3')
    if args.stage == 'summary':
        payload = summarize(args.output)
        print('SUMMARY', {arm: (row['em_count'], row['em'], row['f1'],
                                row['abstained'], row['turns'])
                          for arm, row in (payload or {}).get('per_arm', {}).items()})
        return
    payload = run(args)
    print('DONE', {arm: (row['em_count'], row['em'], row['f1'],
                         row['abstained'], row['turns'])
                   for arm, row in (payload or {}).get('per_arm', {}).items()})
    print('COST', cost())


if __name__ == '__main__':
    main()
