"""Read-only audit of a single domain training chain, without agent calls or scores."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from experiment_data_hybridqa_v1 import PREPARED, lines, read, sha
from fibo_hybridqa.domain_graph_v6 import coverage_record
from fibo_hybridqa.domain_probes_v6 import witness
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.domain_kernel_v6 import schema_breaks, useful
from fibo_hybridqa.sequential_schema_v4 import digest, save


def training_sources(train):
    manifest = read(train / 'manifest.json')
    selection = PREPARED / 'selection_manifest.json'
    if manifest['selection_manifest_sha256'] != sha(selection):
        raise ValueError('Training data manifest differs')
    data = PREPARED / 'train/sources.jsonl'
    if sha(data) != read(selection)['splits']['train']['file_hashes'][data.name]:
        raise ValueError('Training contexts changed')
    return manifest, {s['context_id']: s for s in lines(data)}


def run(train, output, test_reuse=False):
    manifest, sources = training_sources(train)
    if output.resolve().is_relative_to(train.resolve()):
        raise ValueError('Choose a separate output directory')
    output.mkdir(parents=True, exist_ok=False)
    rows, previous, library = [], None, None
    anchors = Counter()
    receipt_contexts = defaultdict(set)
    for n in manifest['indices']:
        folder = train/'questions'/f'{n:03d}'
        record = read(folder/'result.json')
        graph = read(folder/'graph_adopted.json')
        schema = read(folder/'schema_adopted.json')
        functions = read(folder/'functions_adopted.json')
        if graph['context_id'] != record['context_id'] or graph['schema_sha256'] != digest(schema):
            raise ValueError(f'Graph identity mismatch at {n}')
        if previous is not None and (record['previous_schema_sha256'] != digest(previous) or
                                     record['previous_functions_sha256'] != digest(library)):
            raise ValueError(f'Broken checkpoint chain at {n}')
        source = sources[graph['context_id']]
        coverage = read(folder/'requirement_coverage_adopted.json').get('checks', [])
        requirements = read(folder/'requirements.json')['requirements']
        audit = coverage_record(schema, source, graph, coverage, requirements)
        anchors.update(r['status'] for r in audit['requirement_witnesses'])
        save(output/f'{n:03d}.json', audit)
        current = {f['id']: digest(f) for f in functions}
        probes = read(folder/'new_probes.json')
        if manifest.get('function_admission') == 'joint_contract_v1':
            for key, value in [('adopted_schema_sha256', schema), ('adopted_functions_sha256', functions),
                               ('new_probes_sha256', probes)]:
                if record.get(key) != digest(value):
                    raise ValueError(f'Changed {key} at {n}')
        for probe in probes:
            if (probe['question_id'] != record['question_id'] or
                    current.get(probe['function_id']) != probe['definition_sha256']):
                raise ValueError(f'Invalid execution receipt at {n}')
            if useful(probe['value']):
                receipt_contexts[probe['definition_sha256']].add(graph['context_id'])
        rows.append({'n': n, 'schema_breaks': schema_breaks(previous or {}, schema),
                     'missing_from_catalog': [f['id'] for f in library or [] if f['id'] not in current],
                     'shacl_violations': len(audit['shacl']['violations']),
                     'role_conflicts': len(audit['role_conflicts']),
                     'missing_predicates': len(audit['predicate_gaps']),
                     'empty_targets': sum(c['status'] != 'covered'
                                          for c in coverage if c.get('required')),
                     'nonempty_cells': sum(c['nonempty'] for c in audit['columns'].values()),
                     'uncited_cells': sum(len(c['uncited']) for c in audit['columns'].values()),
                     'linked_passages': audit['bridges']['linked_passages'],
                     'passages_citing_facts': audit['bridges']['with_fact_citation']})
        previous, library = schema, functions
    if previous != read(train/'schema_final.json') or library != read(train/'functions_final.json'):
        raise ValueError('Final kernel is not the last checkpoint')
    if test_reuse:
        cross = {f['id']: [] for f in library if len(f['parameters']) == 1}
        for row in rows:
            n = row['n']
            graph = read(train/'questions'/f'{n:03d}'/'graph_adopted.json')
            declared = {p['id'] for k in ('object_properties', 'data_properties') for p in previous[k]}
            if any(f['predicate'] not in declared for k in ('object_facts', 'data_facts') for f in graph[k]):
                raise ValueError(f'Graph {n} needs predicate migration before testing final S')
            graph = enrich(previous, graph)
            for function in library:
                if function['id'] in cross:
                    cross[function['id']].append({'n': n, **witness(function, previous, graph)})
        save(output/'reuse.json', cross)
        print('Contexts with a supported witness per single-slot function:',
              Counter(sum(r['status']=='supported' for r in records) for records in cross.values()))
    counts = {f['id']: len(receipt_contexts[digest(f)]) for f in library}
    totals = {k: sum(row[k] for row in rows) for k in
              ('nonempty_cells', 'uncited_cells', 'linked_passages', 'passages_citing_facts',
               'shacl_violations', 'role_conflicts', 'missing_predicates', 'empty_targets')}
    summary = {'rounds': len(rows), 'required_evidence_checks': dict(anchors), 'schema': {k: len(v) for k, v in previous.items()},
               'functions': len(library), 'output_kinds': dict(Counter(f['output_kind'] for f in library)),
               'nonempty_probe_context_histogram': dict(Counter(counts.values())),
               'rounds_with_schema_breaks': [r['n'] for r in rows if r['schema_breaks']],
               'rounds_with_removed_tools': [r['n'] for r in rows if r['missing_from_catalog']],
               'rounds_with_shape_failures': sum(bool(r['shacl_violations']) for r in rows),
               'rounds_with_predicate_gaps': sum(bool(r['missing_predicates']) for r in rows), **totals}
    save(output/'summary.json', {'summary': summary, 'per_round': rows,
                                 'nonempty_probe_contexts': counts, 'training_manifest_sha256':sha(train/'manifest.json'),
                                 'schema_sha256': digest(previous), 'functions_sha256': digest(library)})
    print(summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--test-reuse', action='store_true')
    args = parser.parse_args()
    run(args.train, args.output, args.test_reuse)
