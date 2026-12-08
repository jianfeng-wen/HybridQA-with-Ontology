"""Run from project root; use --stage prepare/review/report/all. Resumable caches."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import json
from fibo_hybridqa.ontology_retrieval_quality import prepare, review, summarize, METHODS, sha, write

ROOT = Path(__file__).resolve().parents[1]


def validate(output):
    from validate_schema_pilot import reason
    manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
    integrity = {name: sha(ROOT / name) == expected for name, expected in manifest['input_hashes'].items()}
    base = json.loads((ROOT / 'outputs/six_arm_35_15/run/train/schema.json').read_text(encoding='utf-8'))
    results = {}
    for method in METHODS:
        candidate = json.loads((output / method / 'schema.json').read_text(encoding='utf-8'))
        unchanged = {key: base.get(key) == candidate.get(key) for key in
                     ('classes', 'object_properties', 'data_properties', 'instance_constraints')}
        results[method] = {'original_structures_preserved': unchanged,
                           'task_only_hermit': reason(output / method / 'task.owl')}
    report = {'original_input_hashes_match': integrity, 'methods': results,
              'scope': 'Task OWL only. External reference annotations do not validate financial semantic mappings.'}
    write(output / 'validation_report.json', report)
    if not all(integrity.values()) or any(not all(x['original_structures_preserved'].values())
                                         or x['task_only_hermit']['status'] != 'passed' for x in results.values()):
        raise ValueError('Structural/integrity/reasoner validation did not pass; inspect validation_report.json')
    print('Original inputs, schema structures and three task OWL reasoner checks passed.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', choices=['prepare', 'review', 'report', 'validate', 'all'], default='all')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/ontology_retrieval_quality_v1')
    args = parser.parse_args()
    if args.stage in {'prepare', 'all'}:
        print('Prepared concepts:', len(prepare(ROOT, args.output)), flush=True)
    if args.stage in {'review', 'all'}:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(review, ROOT, args.output, method) for method in METHODS]
            for future in as_completed(futures):
                print(future.result(), flush=True)
    if args.stage in {'report', 'all'}:
        report = summarize(args.output)
        print({'concept_count': report['concept_count'], 'methods': report['methods']})
    if args.stage in {'validate', 'all'}:
        validate(args.output)
