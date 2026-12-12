"""Re-run only the answering agent on the saved 15 test schemas and graphs.

Reuses the saved per-question schema.json/graph.json and the frozen functions, so
the only changed factor is the multi-field projection adapter. Never builds,
trains, repairs or edits S/F/G. New output directory, new request cache. Resumable:
questions with a saved result.json are skipped, so a smoke run can precede the rest.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import threading
import time

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, role_environment, score
import run_hybridqa_function_v6 as driver

BASE = ROOT / 'outputs/neighborhood15_20261212_v1'
HOLDOUT = ROOT / 'outputs/schema_generalization_full35_test15_seed20261210_v1/holdout'
DEFAULT = ROOT / 'outputs/projection15_agent_replay_20261212_v1'
TURNS = 8
LOCK = threading.Lock()
COST = {'requests': 0, 'failed': 0, 'elapsed_seconds': 0.0, 'usage': {}}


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
            COST['elapsed_seconds'] = round(COST['elapsed_seconds'] + time.monotonic() - started, 3)
            for key, number in (usage or {}).items():
                if isinstance(number, int):
                    COST['usage'][key] = COST['usage'].get(key, 0) + number
        return text, usage, finish
    ModelClient.complete = complete


def inventory():
    """Per-question saved S/G, checked against the digests the saved traces recorded."""
    functions = read(HOLDOUT / 'functions_frozen.json')
    rows = []
    for row in read(BASE / 'summary.json')['results']:
        n = row['n']
        folder = ROOT / 'outputs' / row['source'] / f'{n:03d}'
        trace = read(folder / 'overlay' / 'trace.json')
        schema = read(folder / 'schema.json')
        graph = read(folder / 'graph.json')
        event = trace['events'][0]
        if s.digest(schema) != event['schema_sha256']:
            raise ValueError(f'Saved schema digest mismatch at {n}')
        if s.digest(functions) != event['function_library_sha256']:
            raise ValueError(f'Frozen functions digest mismatch at {n}')
        rows.append({'n': n, 'source': row['source'], 'folder': str(folder),
                     'schema_sha256': s.digest(schema), 'graph_sha256': s.digest(graph),
                     'baseline_em': row['em'], 'baseline_f1': row['f1'],
                     'baseline_abstained': bool(read(folder / 'overlay' / 'trace.json').get('abstained'))})
    return sorted(rows, key=lambda row: row['n']), functions


def answer_one(n, question, folder, functions, prompt, output):
    schema = deepcopy(read(Path(folder) / 'schema.json'))
    graph = deepcopy(read(Path(folder) / 'graph.json'))
    before = (s.digest(schema), s.digest(graph), s.digest(functions))
    target = output / f'{n:03d}'
    target.mkdir(parents=True, exist_ok=True)
    client = ModelClient(role_environment('main'))
    try:
        trace = run_agent(client, prompt, question['question'], schema, graph, target / 'cache',
                          max_turns=TURNS, functions=deepcopy(functions), mode='hybrid',
                          neighborhood=True)
        if before != (s.digest(schema), s.digest(graph), s.digest(functions)):
            raise RuntimeError('Frozen S/F/G changed during replay at ' + str(n))
        s.save(target / 'trace.json', trace)
        return trace, before
    finally:
        client.close()


def cost():
    with LOCK:
        return {'requests': COST['requests'], 'failed': COST['failed'],
                'elapsed_seconds': COST['elapsed_seconds'], 'usage': dict(COST['usage'])}


def checkpoint(output, rows, planned, failures):
    done = sorted(rows, key=lambda row: row['n'])
    count = len(done)
    payload = {'status': 'completed' if count == len(planned) else 'partial',
               'completed': count, 'expected': len(planned), 'planned': planned,
               'em': sum(row['em'] for row in done) / count if count else 0,
               'f1': sum(row['f1'] for row in done) / count if count else 0,
               'abstained': sum(bool(row['abstained']) for row in done),
               'build_called': False, 'training_called': False, 'judge_called': False,
               'S_F_G_updated': False, 'turns': TURNS, 'mode': 'hybrid', 'neighborhood': True,
               'results': done, 'unscored_errors': failures, 'cost': cost()}
    s.save(output / 'summary.json', payload)
    return payload


def run(output, indices, workers):
    output.mkdir(parents=True, exist_ok=True)
    inventory_rows, functions = inventory()
    sources, questions, gold, metric = load_inputs('test')
    prompt = driver.prompts()['agent']
    plan_path = output / 'plan.json'
    plan = read(plan_path) if plan_path.exists() else {
        'baseline': str(BASE), 'holdout': str(HOLDOUT), 'build_called': False,
        'note': 'Saved per-question S/G reused; only the answering agent re-runs. '
                'The single changed factor is the multi-field projection adapter.'}
    plan.update({'functions_sha256': s.digest(functions), 'prompt_sha256': s.digest(prompt),
                 'turns': TURNS, 'mode': 'hybrid', 'neighborhood': True,
                 'indices': sorted(set(plan.get('indices', [])) | set(indices)),
                 'saved_inputs': {str(row['n']): {'schema_sha256': row['schema_sha256'],
                                                  'graph_sha256': row['graph_sha256']}
                                  for row in inventory_rows}})
    s.save(plan_path, plan)
    observe_requests()
    rows = [read(output / f'{row["n"]:03d}' / 'result.json') for row in inventory_rows
            if (output / f'{row["n"]:03d}' / 'result.json').exists()]
    failures = [read(path) for path in sorted(output.glob('*/unscored_error.json'))]
    todo = [row for row in inventory_rows if row['n'] in indices
            and not (output / f'{row["n"]:03d}' / 'result.json').exists()]

    def one(row):
        n = row['n']
        question = questions[n - 1]
        trace, digests = answer_one(n, question, row['folder'], functions, prompt, output)
        metrics = score(trace, gold[question['id']], metric)
        record = {'n': n, 'question_id': question['id'], 'question': question['question'],
                  'gold': gold[question['id']]['answer_text'], 'source': row['source'],
                  'em': metrics['em'], 'f1': metrics['f1'], 'metrics': metrics,
                  'baseline_em': row['baseline_em'], 'baseline_f1': row['baseline_f1'],
                  'baseline_abstained': row['baseline_abstained'],
                  'abstained': bool(trace.get('abstained')), 'reason': trace.get('reason'),
                  'turns': len(trace.get('events', [])),
                  'schema_sha256': digests[0], 'graph_sha256': digests[1],
                  'tools': [event['action']['action'] for event in trace.get('events', [])],
                  'errors': [event['observation']['error'] for event in trace.get('events', [])
                             if isinstance(event.get('observation'), dict)
                             and 'error' in event['observation']]}
        s.save(output / f'{n:03d}' / 'result.json', record)
        return record

    if todo:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [(pool.submit(one, row), row) for row in todo]
            for future, row in futures:
                try:
                    rows.append(future.result())
                except Exception as exc:  # noqa: BLE001 - recorded, never scored
                    failures.append({'n': row['n'], 'error_type': type(exc).__name__,
                                     'error': str(exc)[:1200], 'not_scored': True})
                    s.save(output / f'{row["n"]:03d}' / 'unscored_error.json', failures[-1])
                payload = checkpoint(output, rows, plan['indices'], failures)
                print('Q', row['n'], 'EM', payload['em'], 'F1', round(payload['f1'], 4),
                      'completed', payload['completed'], '/', payload['expected'], flush=True)
    return checkpoint(output, rows, plan['indices'], failures)


def main():
    parser = argparse.ArgumentParser(description='Re-run the agent on saved 15-question schemas/graphs')
    parser.add_argument('--output', type=Path, default=DEFAULT)
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    if len(set(args.indices)) != len(args.indices):
        parser.error('Duplicate index')
    if not 1 <= args.workers <= 3:
        parser.error('workers must be 1..3')
    payload = run(args.output, set(args.indices), args.workers)
    print('DONE', datetime.now().isoformat(timespec='seconds'), payload['completed'],
          '/', payload['expected'], 'EM', payload['em'], 'F1', payload['f1'],
          'cost', payload['cost'], flush=True)


if __name__ == '__main__':
    main()
