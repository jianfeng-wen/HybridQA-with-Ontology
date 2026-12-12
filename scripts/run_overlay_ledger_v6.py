"""Official question-guided flow with the column-ledger contract and a build audit.

One question goes through: patch (with the mandatory column ledger) -> OWL check ->
build -> deterministic extraction audit -> one repair patch driven by the audit gaps
-> answer -> score. The frozen function library is reused unchanged and nothing is
written into a historical output directory.
"""
import argparse
from copy import deepcopy
from pathlib import Path

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.column_ledger_patch_v6 import LedgerPatch, cross_check
from fibo_hybridqa.event_scope_v6 import repeated_date_clauses, split_scoped_events
from fibo_hybridqa.extraction_coverage_v6 import audit
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, role_environment, score
import run_column_ledger_patch_v6 as patch_driver
import run_event_overlay_v6 as overlay
import run_hybridqa_function_v6 as d

HOLDOUT = ROOT / 'outputs/schema_generalization_full35_test15_seed20261210_v1/holdout'
LEDGER_PROMPT = ROOT / 'prompts/schema_column_ledger_v6.md'
TURNS = 8


def gap_feedback(coverage):
    """Turn a coverage audit into the short list a repair patch must fix."""
    reasons = coverage.get('reasons') or []
    if not reasons:
        return '- none'
    return '\n'.join('- ' + str(reason) for reason in reasons[:12])


def build_once(client, prompt, payload, validator, cache, source):
    value, key = s.invoke(client, prompt, payload, LedgerPatch, validator, cache)
    schema, events = value['schema'], value['events']
    graph, _key, units = d.build_graph(client, overlay.build_prompt(d.prompts()),
                                       source, schema, cache / 'build')
    if events:
        graph = split_scoped_events(graph, events, source)
    return {'schema': schema, 'graph': graph, 'units': units, 'events': events,
            'patch': value['patch'], 'ledger': value['ledger'], 'report': value['report'],
            'constants': value.get('constants', []),
            'constant_report': value.get('constant_report', {}),
            'request_key': key}


def main():
    parser = argparse.ArgumentParser(description='Overlay flow with column ledger and build audit')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    parser.add_argument('--retries', type=int, default=1,
                        help='extra patch attempts driven by the build audit gaps')
    args = parser.parse_args()
    sources, questions, gold, metric = load_inputs('test')
    train, _, _, _ = load_inputs('train')
    material_pool = {}
    for source in train.values():
        material_pool.update(s.source_material(source))
    base = read(HOLDOUT / 'schema_frozen.json')
    functions = read(HOLDOUT / 'functions_frozen.json')
    manifest = read(HOLDOUT / 'manifest.json')
    if s.digest(base) != manifest['schema_sha256'] or s.digest(functions) != manifest['functions_sha256']:
        raise SystemExit('Frozen kernel mismatch')
    ledger_text = LEDGER_PROMPT.read_text(encoding='utf-8')
    prompt = overlay.patch_prompt(d.prompts()) + '\n\n' + ledger_text
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    s.save(output / 'plan.json', {
        'kernel_schema': s.digest(base), 'kernel_functions': s.digest(functions),
        'indices': args.indices, 'prompt_sha256': s.digest(prompt),
        'ledger_prompt_sha256': s.digest(ledger_text), 'retries': args.retries,
        'mode': 'hybrid', 'neighborhood': True, 'turns': TURNS,
        'policy': 'patch with column ledger -> build -> deterministic audit -> '
                  'one repair patch when the audit fails -> answer'})
    rows = []
    for n in args.indices:
        question = questions[n - 1]
        source = sources[question['context_id']]
        material = {**material_pool, **s.source_material(source)}
        sample = d.sampled_source(source)
        clauses = repeated_date_clauses(question['question'], source)
        folder = output / f'{n:03d}'
        folder.mkdir(parents=True, exist_ok=True)
        client = ModelClient(role_environment('main'))
        attempts, coverage, final = [], None, None
        status = 'answered'
        try:
            validator = patch_driver.build_validator(base, material, sample, source, clauses,
                                                       question['question'])
            payload = {'previous_schema': base, 'sampled_source': sample,
                       'question': question['question'], 'required_event_evidence': clauses}
            for attempt in range(args.retries + 1):
                text = prompt
                if attempt:
                    text = prompt + ('\n\nThe build audit of the previous attempt found these gaps. '
                                     'Keep every decision that already works and fix them:\n'
                                     + gap_feedback(coverage))
                state = build_once(client, text, payload, validator, folder / f'attempt{attempt}', source)
                coverage = audit(state['schema'], source, state['graph'], ledger=state['ledger'])
                cross = cross_check(state['ledger'], state['schema'], source)
                attempts.append({'attempt': attempt, 'request_key': state['request_key'],
                                 'ledger': state['ledger'], 'ledger_report': state['report'],
                                 'cross_check': cross,
                                 'schema_sha256': s.digest(state['schema']),
                                 'graph_sha256': s.digest(state['graph']),
                                 'added': {group: len(state['patch'][group + '_upsert'])
                                           for group in base},
                                 'verdict': coverage['verdict'],
                                 'reasons': coverage['reasons']})
                final = state
                if coverage['verdict'] != 'fail':
                    break
            s.save(folder / 'schema.json', final['schema'])
            s.save(folder / 'graph.json', final['graph'])
            s.save(folder / 'units.json', final['units'])
            s.save(folder / 'attempts.json', attempts)
            s.save(folder / 'coverage.json', coverage)
            s.save(folder / 'constant_ledger.json', final['constants'])
            unavailable = (final.get('constant_report') or {}).get('unavailable') or []
            if unavailable:
                # A constant that occurs nowhere in the corpus cannot be answered:
                # abstain now instead of spending eight agent turns.
                result = {'n': n, 'question_id': question['id'],
                          'status': 'unanswerable_constant',
                          'metrics': {'em': 0.0, 'f1': 0.0, 'reference_kind': 'hybridqa',
                                      'answer': None, 'abstained': True,
                                      'score_kind': 'constant_unavailable'},
                          'turns': 0, 'abstained': True,
                          'reason': 'constant not present in the table or linked text: ' +
                                    ', '.join(str(item) for item in unavailable),
                          'attempts': len(attempts), 'audit_verdict': coverage['verdict'],
                          'audit_reasons': coverage['reasons'],
                          'schema_sha256': s.digest(final['schema']),
                          'graph_sha256': s.digest(final['graph']),
                          'ledger': final['ledger'], 'constants': final['constants']}
            else:
                trace = run_agent(client, d.prompts()['agent'], question['question'],
                                  deepcopy(final['schema']), deepcopy(final['graph']),
                                  folder / 'cache' / 'agent', max_turns=TURNS,
                                  functions=deepcopy(functions), mode='hybrid', neighborhood=True)
                s.save(folder / 'trace.json', trace)
                metrics = score(trace, gold[question['id']], metric)
                result = {'n': n, 'question_id': question['id'], 'status': status,
                          'metrics': metrics, 'turns': len(trace.get('events', [])),
                          'abstained': bool(trace.get('abstained')), 'reason': trace.get('reason'),
                          'attempts': len(attempts), 'audit_verdict': coverage['verdict'],
                          'audit_reasons': coverage['reasons'],
                          'schema_sha256': s.digest(final['schema']),
                          'graph_sha256': s.digest(final['graph']),
                          'ledger': final['ledger'], 'constants': final['constants']}
        except Exception as exc:  # noqa: BLE001 - recorded, not scored
            result = {'n': n, 'question_id': question['id'], 'status': 'failed',
                      'error_type': type(exc).__name__, 'error': str(exc)[:1600],
                      'attempts': len(attempts)}
        finally:
            client.close()
        s.save(folder / 'result.json', result)
        rows.append(result)
        print('Q', n, result['status'], result.get('audit_verdict'), result.get('metrics', {}).get('em'),
              'attempts', result.get('attempts'), flush=True)
    summary = {'completed': len([row for row in rows if row['status'] == 'answered']),
               'failed': [row['n'] for row in rows if row['status'] == 'failed'],
               'em': sum(row.get('metrics', {}).get('em', 0) for row in rows) / len(rows),
               'f1': sum(row.get('metrics', {}).get('f1', 0) for row in rows) / len(rows),
               'unanswerable': [row['n'] for row in rows if row['status'] == 'unanswerable_constant'],
            'audit_verdicts': {str(row['n']): row.get('audit_verdict') for row in rows},
               'attempts': {str(row['n']): row.get('attempts') for row in rows},
               'resolved_by_repair': [row['n'] for row in rows
                                      if row.get('attempts', 0) > 1
                                      and row.get('audit_verdict') != 'fail'],
               'rows': rows}
    s.save(output / 'summary.json', summary)
    print('SUMMARY', summary['completed'], '/', len(rows), 'EM', round(summary['em'], 3),
          'F1', round(summary['f1'], 3), 'resolved_by_repair', summary['resolved_by_repair'])


if __name__ == '__main__':
    main()
