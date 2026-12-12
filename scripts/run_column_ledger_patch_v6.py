"""Patch-only experiment: force a column ledger and measure how often it is complete.

No graph is built and no question is answered, so the run isolates one question:
given the mandatory column ledger, does the question-guided patch account for every
table column, and does the deterministic classifier agree with what it claims?
"""
import argparse
from copy import deepcopy
from pathlib import Path

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.column_ledger_patch_v6 import (LedgerPatch, cross_check, header_columns,
                                                 ledger_feedback, validate_constants, validate_ledger)
from fibo_hybridqa.event_scope_v6 import repeated_date_clauses, validate_scopes
from fibo_hybridqa.model_client_v4 import ModelClient
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, role_environment
import run_event_overlay_v6 as overlay
import run_hybridqa_function_v6 as d

HOLDOUT = ROOT / 'outputs/schema_generalization_full35_test15_seed20261210_v1/holdout'
LEDGER_PROMPT = ROOT / 'prompts/schema_column_ledger_v6.md'


def build_validator(base, material, sample, source, clauses, question=''):
    """Patch contract plus the ledger contract, both enforced before the patch is used."""
    existing = {element['id']: element for group in base.values() for element in group}

    def same_declaration(incoming, current):
        """True when an upsert merely re-declares an existing element unchanged."""
        for field_name in ('label', 'domain', 'range', 'datatype', 'kind'):
            if field_name in incoming or field_name in current:
                if incoming.get(field_name) != current.get(field_name):
                    return False
        return True

    def check(proposal):
        proposal = deepcopy(proposal)
        events = proposal.pop('repeated_events', [])
        ledger = proposal.pop('column_ledger', [])
        constants = proposal.pop('constant_ledger', [])
        if clauses and not events:
            raise ValueError('Multiple dated roles found; declare the independent event and '
                             'repeated_events composite key.')
        proposal['constraints_upsert'] = []
        if proposal['remove_ids']:
            raise ValueError('No removals')
        for group in base:
            kept = []
            for element in proposal[group + '_upsert']:
                if element['id'] in existing:
                    if same_declaration(element, existing[element['id']]):
                        continue  # reuse the existing element; cite it in the ledger instead
                    raise ValueError('Omit existing ID ' + element['id'] +
                                     '; to reuse it unchanged, cite it in column_ledger.element_ids')
                s.check_evidence(element['evidence'], s.source_material(source))
                kept.append(element)
            proposal[group + '_upsert'] = kept
        schema = d.policy.patch_schema(base, proposal, material, sample)
        validate_scopes(schema, events)
        report = validate_ledger(ledger, schema, source)
        if not report['ok']:
            raise ValueError('Column ledger rejected: ' + ledger_feedback(report))
        constant_report = (validate_constants(constants, schema, source, question)
                           if question else {'ok': True, 'errors': [], 'unavailable': []})
        if not constant_report['ok']:
            raise ValueError('Constant ledger rejected: ' + '; '.join(constant_report['errors'][:10]))
        return {'patch': proposal, 'events': events, 'ledger': ledger,
                'constants': constants, 'constant_report': constant_report,
                'schema': schema, 'report': report}
    return check


def main():
    parser = argparse.ArgumentParser(description='Patch-only column-ledger experiment')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    args = parser.parse_args()
    sources, questions, gold, _metric = load_inputs('test')
    train, _, _, _ = load_inputs('train')
    material_pool = {}
    for source in train.values():
        material_pool.update(s.source_material(source))
    base = read(HOLDOUT / 'schema_frozen.json')
    manifest = read(HOLDOUT / 'manifest.json')
    if s.digest(base) != manifest['schema_sha256']:
        raise SystemExit('Frozen Schema mismatch')
    ledger_prompt = LEDGER_PROMPT.read_text(encoding='utf-8')
    prompt = overlay.patch_prompt(d.prompts()) + '\n\n' + ledger_prompt
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    s.save(output / 'plan.json', {
        'kernel': s.digest(base), 'indices': args.indices,
        'prompt_sha256': s.digest(prompt), 'ledger_prompt_sha256': s.digest(ledger_prompt),
        'build_called': False, 'answer_called': False,
        'rule': 'every non-label column needs exactly one disposition; ids must exist '
                'in the patched Schema with a compatible kind'})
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
        record = {'n': n, 'question_id': question['id'], 'question': question['question'],
                  'gold': gold[question['id']]['answer_text'],
                  'columns': [header for _column, header in header_columns(source)]}
        try:
            value, key = s.invoke(client, prompt,
                                  {'previous_schema': base, 'sampled_source': sample,
                                   'question': question['question'],
                                   'required_event_evidence': clauses},
                                  LedgerPatch,
                                  build_validator(base, material, sample, source, clauses,
                                                   question['question']),
                                  folder)
            schema = value['schema']
            report = value['report']
            ledger = value['ledger']
            cross = cross_check(ledger, schema, source)
            from fibo_hybridqa.schema_invariants_v6 import invariants
            invariants_record = invariants(schema, source, question['question'], ledger)
            record.update({'request_key': key,
                           'patch': value['patch'], 'repeated_events': value['events'],
                           'ledger': ledger, 'ledger_report': report, 'cross_check': cross,
                           'constants': value['constants'],
                           'constant_report': value['constant_report'],
                           'invariants': invariants_record,
                           'schema_sha256': s.digest(schema), 'status': 'ledger_complete'})
            s.save(folder / 'schema.json', schema)
        except Exception as exc:  # noqa: BLE001 - recorded, not scored
            record.update({'status': 'patch_failed', 'error_type': type(exc).__name__,
                           'error': str(exc)[:1600]})
        finally:
            client.close()
        s.save(folder / 'record.json', record)
        rows.append(record)
        print('Q', n, record['status'], record.get('ledger_report', {}).get('counts'),
              'cross_ok', record.get('cross_check', {}).get('agree'), flush=True)
    summary = {
        'status': {state: sum(1 for row in rows if row['status'] == state)
                   for state in ('ledger_complete', 'patch_failed')},
        'complete': [row['n'] for row in rows if row['status'] == 'ledger_complete'],
        'failed': [row['n'] for row in rows if row['status'] == 'patch_failed'],
        'cross_disagreements': {str(row['n']): row['cross_check']['disagreements']
                                for row in rows if row.get('cross_check')},
        'invariant_violations': {str(row['n']): [v['invariant'] for v in row.get('invariants', {}).get('violations', [])]
                                 for row in rows},
        'dispositions': {str(row['n']): row.get('ledger_report', {}).get('counts')
                         for row in rows},
        'rows': rows,
    }
    s.save(output / 'summary.json', summary)
    print('SUMMARY', summary['status'], 'cross_disagree',
          [n for n, disagreements in summary['cross_disagreements'].items() if disagreements])


if __name__ == '__main__':
    main()
