"""Extraction-coverage audit: which saved graphs provably lost table or relation facts?"""
import argparse
import json
from pathlib import Path

from fibo_hybridqa.extraction_coverage_v6 import audit
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read

BASE = ROOT / 'outputs/neighborhood15_20261212_v1'
GATE = ROOT / 'outputs/schema_gate_saved15_20261212_v1'


def question_files(folders, n):
    folder = folders[n]
    return (read(folder / 'schema.json'), read(folder / 'graph.json'))


def decision_for(gate_dir, n):
    path = gate_dir / f'{n:03d}' / 'gate.json'
    if not path.exists():
        return None
    return read(path)['decision']


def main():
    parser = argparse.ArgumentParser(description='Deterministic extraction-coverage audit')
    parser.add_argument('--baseline', type=Path, default=BASE)
    parser.add_argument('--gate', type=Path, default=GATE)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    args = parser.parse_args()
    sources, questions, gold, _metric = load_inputs('test')
    summary = read(args.baseline / 'summary.json')
    folders = {row['n']: ROOT / 'outputs' / row['source'] / f"{row['n']:03d}"
               for row in summary['results']}
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for n in args.indices:
        question = questions[n - 1]
        source = sources[question['context_id']]
        schema, graph = question_files(folders, n)
        decision = decision_for(args.gate, n)
        record = audit(schema, source, graph, decision)
        record['n'] = n
        record['question_id'] = question['id']
        record['question'] = question['question']
        record['gold'] = gold[question['id']]['answer_text']
        record['inputs'] = {'schema': str(args.baseline / f'{n:03d}' / 'schema.json'),
                            'graph': str(args.baseline / f'{n:03d}' / 'graph.json'),
                            'requirements_from': str(args.gate / f'{n:03d}' / 'gate.json')
                            if decision else None}
        json.dump(record, (output / f'{n:03d}.json').open('w', encoding='utf-8'),
                  ensure_ascii=False, indent=2)
        rows.append(record)
        missing = [check['header'] for check in record['table']['columns']
                   if check['status'] != 'covered']
        print(f"Q{n:<2} {record['verdict']:<4} 列缺={missing} "
              f"关系缺={[c['property_id'] for c in record['relations']['dropped_edge']][:4]} "
              f"need缺={[g['requirement_id'] for g in record['needs']]}", flush=True)
    summary = {
        'verdicts': {level: sum(1 for row in rows if row['verdict'] == level)
                     for level in ('pass', 'warn', 'fail')},
        'columns_missing': {str(row['n']): [check['header'] for check in row['table']['columns']
                                            if check['status'] != 'covered'] for row in rows},
        'relations_dropped': {str(row['n']): [check['property_id']
                                              for check in row['relations']['dropped_edge']]
                              for row in rows},
        'needs_missing': {str(row['n']): [gap['requirement_id'] for gap in row['needs']]
                          for row in rows},
        'issue_kinds': {str(row['n']): row['issues']['by_kind'] for row in rows},
        'questions': [{'n': row['n'], 'verdict': row['verdict'], 'reasons': row['reasons']}
                      for row in rows],
    }
    json.dump(summary, (output / 'summary.json').open('w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('SUMMARY', summary['verdicts'])
    return summary


if __name__ == '__main__':
    main()
