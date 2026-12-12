"""Audit every table column's Schema abstraction on the saved 15 questions."""
import argparse
import json
from pathlib import Path

from fibo_hybridqa.column_ledger_v6 import audit_columns
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read

HOLDOUT = ROOT / 'outputs/schema_generalization_full35_test15_seed20261210_v1/holdout'


def main():
    parser = argparse.ArgumentParser(description='Column-ledger audit of patched Schemas')
    parser.add_argument('--baseline', type=Path,
                        default=ROOT / 'outputs/neighborhood15_20261212_v1')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    args = parser.parse_args()
    sources, questions, gold, _metric = load_inputs('test')
    base = read(HOLDOUT / 'schema_frozen.json')
    folders = {row['n']: ROOT / 'outputs' / row['source'] / f"{row['n']:03d}"
               for row in read(args.baseline / 'summary.json')['results']}
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for n in args.indices:
        question = questions[n - 1]
        source = sources[question['context_id']]
        folder = folders[n]
        schema = read(folder / 'schema.json')
        graph = read(folder / 'graph.json')
        record = audit_columns(schema, source, graph, base)
        record.update({'n': n, 'question_id': question['id'], 'question': question['question'],
                       'gold': gold[question['id']]['answer_text']})
        json.dump(record, (output / f'{n:03d}.json').open('w', encoding='utf-8'),
                  ensure_ascii=False, indent=2)
        rows.append(record)
        summary = record['summary']
        print(f"Q{n:<2} {summary['status']:<8} 列={summary['columns']:<2} "
              f"未归类={summary['unclassified']} 歧义={summary['ambiguous']} "
              f"有词无事实={summary['classified_without_facts']}", flush=True)
    payload = {
        'status': {level: sum(1 for row in rows if row['summary']['status'] == level)
                   for level in ('complete', 'review', 'gap')},
        'columns_total': sum(row['summary']['columns'] for row in rows),
        'columns_unclassified': sum(len(row['summary']['unclassified']) for row in rows),
        'unclassified_by_question': {str(row['n']): row['summary']['unclassified'] for row in rows},
        'ambiguous_by_question': {str(row['n']): row['summary']['ambiguous'] for row in rows},
        'classified_without_facts': {str(row['n']): row['summary']['classified_without_facts']
                                     for row in rows},
        'from_patch': {str(row['n']): row['summary']['from_patch'] for row in rows},
        'questions': [{'n': row['n'], 'status': row['summary']['status'],
                       'summary': row['summary']} for row in rows],
    }
    json.dump(payload, (output / 'summary.json').open('w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('SUMMARY', payload['status'],
          'columns', payload['columns_total'],
          'unclassified', payload['columns_unclassified'])
    return payload


if __name__ == '__main__':
    main()
