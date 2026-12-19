"""Validate the composer on a saved, immutable batch R/S/G using remote APIs."""
import argparse
from pathlib import Path

import run_batch_hybridqa_v6 as batch
from experiment_data_hybridqa_v1 import load_inputs, read, role_environment

from fibo_hybridqa import sequential_schema_v4 as s


def run(training, output, number=1):
    training, output = training.resolve(), output.resolve()
    if training == output or training in output.parents or output in training.parents:
        raise ValueError('Output must be separate from the historical training directory')
    if output.exists() and any(output.iterdir()):
        raise ValueError('Use a fresh output directory')
    status = read(training/'summary.json')
    if status.get('mode') != 'batch_v6':
        raise ValueError('Expected batch_v6 input')
    receipt = next(r for r in status['batches'] if r['batch'] == number)
    indices = receipt['indices']
    folder = training/'batches'/f'{number:03d}'
    inputs = {k: folder/f'{k}_adopted.json' for k in ('schema', 'graph', 'functions')}
    kernel = {k: read(p) for k, p in inputs.items()}
    digests = {k: s.digest(v) for k, v in kernel.items()}
    req = read(folder/'requirements.json')['requirements']
    sources, questions, gold, metric = load_inputs()
    questions = [{**q, 'table_title': sources[q['context_id']]['table']['title']} for q in questions]
    corpora = batch.current_sources(sources, questions, indices)
    material = {}
    for source in corpora.values():
        material.update(s.source_material(source))
    output.mkdir(parents=True, exist_ok=True)
    s.save(output/'manifest.json', {'mode': 'function_composition_diagnostic_v6',
        'input_training': str(training), 'indices': indices, 'fixed_input_digests': digests,
        'protocol': batch.protocol(), 'certifies_historical_kernel': False})
    client = batch.legacy.ModelClient(role_environment('main'))
    judge = batch.legacy.ModelClient(role_environment('judge'))
    try:
        functions, tests = batch.function_proposal(client, kernel['schema'], kernel['graph'], questions,
            indices, req, kernel['functions'], material, output, {})
        results = batch.answer(client, kernel['schema'], kernel['graph'], functions, questions,
                               indices, gold, metric, output)
        diagnosis = batch.review(judge, corpora, kernel['schema'], kernel['graph'], functions,
                                 tests, results, req, questions, gold, output)
    finally:
        client.close()
        judge.close()
    if digests != {k: s.digest(read(p)) for k, p in inputs.items()}:
        raise ValueError('Historical kernel changed during diagnosis')
    report = read(output/'catalog_validation.json')
    summary = {'mode': 'function_composition_diagnostic_v6', 'status': 'completed',
        'completed': len(results), 'functions': len(functions), 'kernel_inputs_unchanged': True,
        'certifies_historical_kernel': False,
        'composition_blocking_tasks': report['blocking_tasks'],
        'review_passed': not any(i['blocking'] for i in diagnosis['issues']),
        'em': sum(r['metrics']['em'] for r in results)/len(results),
        'f1': sum(r['metrics']['f1'] for r in results)/len(results),
        'tasks': [{'task': r['task'], 'answer': r['trace'].get('answer'),
                   'abstained': r['trace'].get('abstained'), 'metrics': r['metrics']} for r in results]}
    s.save(output/'summary.json', summary)
    print('COMPOSITION DONE', len(functions), summary['em'], summary['f1'], summary['review_passed'], flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--batch', type=int, default=1)
    args = parser.parse_args()
    run(args.training, args.output, args.batch)
