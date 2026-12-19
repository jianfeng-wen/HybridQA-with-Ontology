"""Diagnose typed argument binding on an immutable historical batch S/G/F.

This does not certify or freeze the input kernel; it never retrains S/G/F.
"""
import argparse
from pathlib import Path

import run_batch_hybridqa_v6 as batch
from experiment_data_hybridqa_v1 import load_inputs, read, role_environment

from fibo_hybridqa import sequential_schema_v4 as s


def run(training, output, batch_number=1):
    training, output = training.resolve(), output.resolve()
    if training == output or training in output.parents or output in training.parents:
        raise ValueError('Use an output directory separate from the historical kernel')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Use a fresh diagnostic output directory')
    status = read(training/'summary.json')
    if status.get('mode') != 'batch_v6':
        raise ValueError('Expected a batch_v6 training artifact')
    receipt = next(row for row in status['batches'] if row['batch'] == batch_number)
    folder = training/'batches'/f'{batch_number:03d}'
    paths = {name: folder/f'{name}_adopted.json' for name in ('schema', 'graph', 'functions')}
    kernel = {name: read(path) for name, path in paths.items()}
    digests = {name: s.digest(value) for name, value in kernel.items()}
    sources, questions, gold, metric = load_inputs()
    questions = [{**q, 'table_title': sources[q['context_id']]['table']['title']} for q in questions]
    output.mkdir(parents=True, exist_ok=True)
    s.save(output/'manifest.json', {'mode': 'schema_argument_diagnostic_v6',
        'input_training': str(training), 'batch': batch_number, 'indices': receipt['indices'],
        'input_freeze_ready': status['freeze_ready'], 'kernel_digests': digests,
        'protocol': batch.protocol(), 'rebuilds_or_certifies_kernel': False})
    client = batch.legacy.ModelClient(role_environment('main'))
    try:
        results = batch.answer(client, kernel['schema'], kernel['graph'], kernel['functions'],
                               questions, receipt['indices'], gold, metric, output)
    finally:
        client.close()
    if digests != {name: s.digest(read(path)) for name, path in paths.items()}:
        raise ValueError('Historical input kernel changed during diagnosis')
    summary = {'mode': 'schema_argument_diagnostic_v6', 'status': 'completed',
        'completed': len(results), 'kernel_unchanged': True, 'certifies_freeze_readiness': False,
        'em': sum(r['metrics']['em'] for r in results)/len(results),
        'f1': sum(r['metrics']['f1'] for r in results)/len(results),
        'tasks': [{'task': r['task'], 'answer': r['trace'].get('answer'),
                   'abstained': r['trace'].get('abstained'),
                   'errors': [e['observation']['error'] for e in r['trace'].get('events', [])
                              if 'error' in e.get('observation', {})]} for r in results]}
    s.save(output/'summary.json', summary)
    print('DIAGNOSTIC DONE', summary['completed'], summary['em'], summary['f1'], flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--batch', type=int, default=1)
    args = parser.parse_args()
    run(args.training, args.output, args.batch)
