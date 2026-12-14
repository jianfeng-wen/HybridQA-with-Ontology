"""Check provenance before comparing an online training run with a saved-graph replay."""
import argparse
from pathlib import Path
from statistics import fmean

from experiment_data_hybridqa_v1 import read, sha
from fibo_hybridqa.sequential_schema_v4 import digest, save


def require(ok, item):
    if not ok:
        raise ValueError(f'Replay provenance mismatch: {item}')


def inventory(rows):
    index = {r['sequence']: r for r in rows}
    require(index and len(index) == len(rows), 'empty or duplicate sequences')
    require(len({r['question_id'] for r in rows}) == len(rows), 'duplicate questions')
    return index


def catalog(functions):
    index = {f['id']: digest(f) for f in functions}
    require(len(index) == len(functions), 'duplicate functions')
    return index


def compare(train, replay):
    manifest = read(replay/'manifest.json')
    frozen = read(replay/'functions_frozen.json')
    schema = read(replay/'schema_frozen.json')
    require(digest(frozen) == manifest['functions_sha256'], 'frozen functions')
    require(digest(schema) == manifest['schema_sha256'], 'frozen schema')
    require(read(train/'functions_final.json') == frozen, 'training library')
    require(read(train/'schema_final.json') == schema, 'training schema')
    final = catalog(frozen)
    graphs = inventory(read(replay/'graph_inventory.json'))
    rows = inventory(read(replay/'question_results.json'))
    require(rows.keys() == graphs.keys() == set(read(train/'manifest.json')['indices']), 'cohort')
    details = []
    previous = None
    for n in read(train/'manifest.json')['indices']:
        row, graph = rows[n], graphs[n]
        folder = train/'questions'/f'{n:03d}'
        original = read(folder/'result.json')
        audit = read(replay/'questions'/f'{n:03d}'/'input_audit.json')
        for field in ('question_id', 'context_id'):
            require(original[field] == row[field] == graph[field] == audit[field], (n, field))
        require(sha(folder/'graph_adopted.json') == graph['source_graph_sha256']
                == row['graph_sha256'] == audit['graph_file_sha256'], (n, 'graph'))
        require(digest(read(folder/'schema_adopted.json')) == graph['training_schema_sha256']
                == audit['graph_training_schema_sha256'], (n, 'schema'))
        require(audit['functions_sha256'] == manifest['functions_sha256'] and
                audit['agent_schema_sha256'] == manifest['schema_sha256'], (n, 'replay kernel'))
        if previous is not None:
            require(previous == original['previous_functions_sha256'], (n, 'catalog chain'))
        funcs = read(folder/'functions_adopted.json')
        previous = digest(funcs)
        current = catalog(funcs)
        require(original['final'] == row['online_training'], (n, 'online reference'))
        online, repeated = original['final'], row['metrics']
        details.append({'n': n, 'question_id': row['question_id'], 'catalog_size': len(current),
                        'removed': sorted(current.keys() - final.keys()),
                        'changed': sorted(k for k in current.keys() & final if current[k] != final[k]),
                        'lost_em': online['em'] > repeated['em'],
                        'gained_em': online['em'] < repeated['em'],
                        'replay_abstained': repeated['abstained']})
    require(previous == manifest['functions_sha256'], 'last checkpoint')
    return {'summary': {'n': len(rows), 'library_size': len(final),
                        'functions_sha256': manifest['functions_sha256'],
                        'limitation': manifest.get('comparison_limitation'),
                        'rounds_with_removals': [d['n'] for d in details if d['removed']],
                        'rounds_with_changes': [d['n'] for d in details if d['changed']],
                        'lost': [d['n'] for d in details if d['lost_em']],
                        'gained': [d['n'] for d in details if d['gained_em']],
                        **{side: {k: fmean(r[side][k] for r in rows.values()) for k in ('em', 'f1')}
                           for side in ('online_training', 'metrics')}},
            'rounds': details}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', type=Path, required=True)
    parser.add_argument('--replay', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if any(args.output.resolve().is_relative_to(p.resolve()) for p in (args.train, args.replay)):
        parser.error('Use a new output directory outside the historical inputs')
    result = compare(args.train, args.replay)
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output/'lineage.json', result)
    print(result['summary'])
