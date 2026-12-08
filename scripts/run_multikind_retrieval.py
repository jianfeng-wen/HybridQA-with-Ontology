"""Fresh output; original class-only experiment remains intact."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import json
from fibo_hybridqa.multikind_retrieval import prepare, review, summarize, ARMS
from fibo_hybridqa.ontology_retrieval_quality import write, sha

ROOT = Path(__file__).resolve().parents[1]


def validate_outputs(output):
    import numpy as np
    from validate_schema_pilot import reason
    manifest = json.loads((output/'manifest.json').read_text(encoding='utf-8'))
    inputs = {name: sha(ROOT/name) == digest for name, digest in manifest['input_hashes'].items()}
    matrix = np.load(output/'query_vectors.npy', allow_pickle=False)
    vector_checks = {'sha256_matches': sha(output/'query_vectors.npy') == manifest['query_vectors_sha256'],
                     'queries_sha256_matches': sha(output/'queries.json') == manifest['queries_sha256'],
                     'shape_matches': list(matrix.shape) == manifest['query_shape'],
                     'finite': bool(np.isfinite(matrix).all()),
                     'normalized': bool(np.allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-5))}
    base = json.loads((ROOT/'outputs/six_arm_35_15/run/train/schema.json').read_text(encoding='utf-8'))
    results = {}
    for arm in ARMS:
        schema = json.loads((output/arm/'schema.json').read_text(encoding='utf-8'))
        structures = {k: schema.get(k) == base.get(k) for k in ('classes', 'object_properties', 'data_properties', 'instance_constraints')}
        results[arm] = {'structures_unchanged': structures, 'task_only_hermit': reason(output/arm/'task.owl')}
    write(output/'validation_report.json', {'original_input_hashes_match': inputs, 'query_vectors': vector_checks, 'arms': results,
                                           'scope': 'Task OWL annotation-only; consistency does not validate mappings.'})
    if not all(inputs.values()) or not all(vector_checks.values()) or any(not all(r['structures_unchanged'].values()) or r['task_only_hermit']['status'] != 'passed' for r in results.values()):
        raise ValueError('Validation failed; inspect validation_report.json')
    print('All input/vector/structure/reasoner checks passed.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', choices=['prepare', 'review', 'report', 'validate', 'all'], default='all')
    parser.add_argument('--output', type=Path, default=ROOT/'outputs/multikind_retrieval_v1')
    args = parser.parse_args()
    if args.stage in {'prepare', 'all'}:
        print(prepare(ROOT, args.output), flush=True)
    if args.stage in {'review', 'all'}:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(review, ROOT, args.output, arm): arm for arm in ARMS}
            for future in as_completed(futures):
                print(futures[future], future.result(), flush=True)
    if args.stage in {'report', 'all'}:
        result = summarize(args.output)
        print({arm: value['decisions'] for arm, value in result['arms'].items()}, flush=True)
    if args.stage in {'validate', 'all'}:
        validate_outputs(args.output)
