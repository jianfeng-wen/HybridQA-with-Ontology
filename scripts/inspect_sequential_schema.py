"""Read-only artifact/sequence audit, plus final OWL consistency check."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from fibo_hybridqa.sequential_schema import (digest, check_schema, check_graph,
    patch_functions, source_material, save, schema_diff, function_diff)
from run_sequential_schema import ROOT, PREPARED, RAW, read, sha
from validate_schema_pilot import reason


def inspect(output):
    manifest = read(output/'manifest.json')
    source_rows = list(map(json.loads, (PREPARED/'sources.jsonl').read_text(encoding='utf-8').splitlines()))
    sources = {s['context_id']: s for s in source_rows}
    material = {}
    for source in source_rows:
        material.update(source_material(source))
    schema, functions = read(output/'schema_final.json'), read(output/'functions_final.json')
    check_schema(schema, material)
    patch_functions([], {'upsert': functions, 'rationale': 'artifact audit'}, schema, material)
    results = [read(p) for p in sorted((output/'questions').glob('*/result.json'))]
    continuity, graph_checks, fixes, fact_counts = [], [], [], Counter()
    previous_schema, previous_functions = {'classes': [], 'object_properties': [], 'data_properties': [], 'constraints': []}, []
    for r in results:
        folder = output/'questions'/f"{r['sequence']:03d}"
        adopted, adopted_functions = read(folder/'schema_adopted.json'), read(folder/'functions_adopted.json')
        continuity.append({'sequence': r['sequence'],
                           'schema_chain': digest(previous_schema) == r['previous_schema_sha256'],
                           'function_chain': digest(previous_functions) == r['previous_functions_sha256'],
                           'schema_file_matches': digest(adopted) == r['adopted_schema_sha256'],
                           'function_file_matches': digest(adopted_functions) == r['adopted_functions_sha256']})
        for phase in ('initial', 'repaired'):
            path = folder/phase/'graph.json'
            if not path.exists(): continue
            graph = read(path)
            schema_path = folder/('schema_draft.json' if phase == 'initial' else 'schema_repaired.json')
            current_schema = read(schema_path)
            checked = check_graph({k: graph[k] for k in ('entities','object_facts','data_facts','issues')},
                                  current_schema, source_material(sources[r['context_id']]))
            graph_checks.append({'sequence': r['sequence'], 'phase': phase,
                                 'context_matches': graph['context_id'] == r['context_id'],
                                 'schema_version_matches': graph['schema_sha256'] == digest(current_schema),
                                 'valid_facts': len(checked['object_facts'])+len(checked['data_facts']),
                                 'quarantined': len(graph.get('quarantined',[]))})
            fact_counts['valid'] += len(checked['object_facts'])+len(checked['data_facts'])
            fact_counts['quarantined'] += len(graph.get('quarantined',[]))
        if r['schema_repair_adopted'] or r['function_repair_adopted']:
            fixes.append({'sequence': r['sequence'], 'question_id': r['question_id'],
                          'schema_diff': r['repair_changes'], 'function_diff': r['function_repair_changes']})
        previous_schema, previous_functions = adopted, adopted_functions
    labels = defaultdict(list)
    for c in schema['classes']:
        labels[c['label'].strip().casefold()].append(c['id'])
    duplicates = {label: ids for label, ids in labels.items() if len(ids)>1}
    validation = reason(output/'schema_final.owl')
    report = {'questions_completed': len(results), 'expected_questions': manifest['question_limit'],
              'all_questions_present': len(results) == manifest['question_limit'] and [r['sequence'] for r in results] == list(range(1, len(results)+1)),
              'question_ids_unique': len({r['question_id'] for r in results}) == len(results),
              'original_inputs_unchanged': {p: sha(ROOT/p) == h for p,h in manifest['input_hashes'].items()},
              'raw_train_unchanged': sha(RAW) == manifest['raw_train_sha256'],
              'final_matches_chain': schema == previous_schema and functions == previous_functions,
              'continuity': continuity, 'graph_checks': graph_checks,
              'graph_fact_counts': dict(fact_counts), 'final_hermit': validation,
              'duplicate_class_labels': duplicates, 'adopted_repair_examples': fixes,
              'semantic_quality_limit': 'Evidence substrings/types/logic validated; no independent human semantic gold.'}
    save(output/'artifact_audit.json', report)
    passed = (report['all_questions_present'] and report['question_ids_unique'] and report['final_matches_chain']
              and all(report['original_inputs_unchanged'].values()) and report['raw_train_unchanged']
              and validation['status'] == 'passed'
              and all(all(v for k,v in row.items() if k!='sequence') for row in continuity)
              and all(row['context_matches'] and row['schema_version_matches'] for row in graph_checks))
    print({'passed': passed, 'completed': len(results), 'graphs': len(graph_checks), 'fact_counts': dict(fact_counts),
           'final_classes': len(schema['classes']), 'functions': len(functions), 'adopted_repairs': len(fixes),
           'duplicate_class_labels': duplicates})
    if not passed:
        raise ValueError('Artifact audit failed; inspect artifact_audit.json')


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=ROOT/'outputs/sequential_schema_35_v1')
    inspect(parser.parse_args().output)
