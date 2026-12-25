"""Compose, compile, and execute domain functions independently on one fixed G."""
from collections import Counter
from copy import deepcopy

from pydantic import Field

from . import domain_requirements_v6 as domain
from . import sequential_schema_v4 as s
from . import temporal_function_contract_v6 as temporal_contract
from .domain_kernel_v6 import useful
from .function_catalog_policy_v6 import check_proposal, exercise, select_catalog
from .prompt_templates_v6 import load_prompt
from .temporal_profile_v6 import guidance as temporal_guidance
from .typed_composition_v6 import catalog, compile_function


class CandidatePatch(s.Strict):
    # Parse function bodies separately so one malformed function cannot prevent
    # validation and testing of the other candidates in the same response.
    upsert: list[dict] = Field(default_factory=list)
    remove_ids: list[str] = Field(default_factory=list)
    tests: list[dict] = Field(default_factory=list)
    rationale: str


class Unsupported(s.Strict):
    task: int
    reason: str


class Candidates(s.Strict):
    function_patch: CandidatePatch
    test_tasks: list[int]
    unsupported: list[Unsupported]


GUIDANCE = load_prompt('function_rules') + temporal_guidance('compose')




def compose(client, prompt, payload, schema, graph, previous, material, folder,
            question_for_task, *, max_rounds=3):
    if max_rounds < 1 or max_rounds > 3:
        raise ValueError('Composer rounds must be in 1..3')
    indices = [q['task'] for q in payload['tasks']]
    task_contracts = temporal_contract.plan(client, payload['tasks'], schema, graph, material, folder,
                                           requirements=payload.get('requirements'))
    working = deepcopy(previous)
    observations, rounds, pending, unsupported = [], [], [], []
    for attempt in range(max_rounds):
        response, key = s.invoke(client, prompt + GUIDANCE,
            {**payload, 'previous_functions': working, 'pending_functions': pending,
             'temporal_task_contracts': list(task_contracts.values()),
             'operator_contracts': catalog(), 'function_contract': s.FunctionDef.model_json_schema(),
             'test_contract': s.FunctionTest.model_json_schema()},
            Candidates, lambda v: v, folder/'cache'/f'compose_{attempt:03d}')
        patch = response['function_patch']
        round_folder = folder/'composition'/f'{attempt:03d}'
        s.save(round_folder/'proposal.json', {'request_key': key, 'proposal': response})
        errors, compiled, tests, round_receipts = [], [], [], []
        if patch['remove_ids']:
            errors.append({'function_id': '*', 'stage': 'migration', 'error': 'Function removal requires migration'})
        if len(response['test_tasks']) != len(patch['tests']):
            errors.append({'function_id': '*', 'stage': 'tests', 'error': 'test_tasks must align with tests'})
        else:
            for raw, task in zip(patch['tests'], response['test_tasks'], strict=True):
                try:
                    if task not in indices:
                        raise ValueError('Test task outside current batch')
                    tests.append((s.FunctionTest.model_validate(raw).model_dump(), task))
                except (ValueError, TypeError) as exc:
                    errors.append({'function_id': raw.get('function_id', '?'), 'stage': 'test_contract',
                                   'error': str(exc)[:1600]})
        counts = Counter(raw['id'] for raw in patch['upsert'] if isinstance(raw.get('id'), str))
        for raw in patch['upsert']:
            fid, stage = raw.get('id', '?'), 'compile'
            audit = None
            try:
                if patch['remove_ids']:
                    raise ValueError('Repair removal request before proposing catalog updates')
                if counts[fid] != 1:
                    raise ValueError('Duplicate function ID in proposal')
                body = s.FunctionDef.model_validate(raw).model_dump()
                for ev in body.get('evidence', []):
                    if ev.get('source_id') in material:
                        ev['quote'] = domain.exact_span(material[ev['source_id']], ev['quote'])
                for spec in body.get('fixed_filters', []):
                    for ev in spec['evidence']:
                        if ev.get('source_id') in material:
                            ev['quote'] = domain.exact_span(material[ev['source_id']], ev['quote'])
                body, audit = compile_function(body, schema)
                compiled.append({'function': body, 'compilation': audit})
                own = [(test, task) for test, task in tests if test['function_id'] == fid]
                stage = 'validation'
                proposal = {'upsert': [body], 'remove_ids': [], 'tests': [t for t, _ in own],
                            'rationale': patch['rationale']}
                check_proposal(working, proposal, schema, material, graph)
                library, _ = s.patch_functions(working, proposal, schema, material)
                stage = 'execution'
                records = []
                for test, task in own:
                    rec = exercise(client, question_for_task(task), schema, graph, library,
                                   [test], round_folder/'cache')[0]
                    rec['task'] = task
                    if rec['status'] == 'passed' and test.get('expectation') != 'empty':
                        try:
                            temporal_contract.require_task_execution(body, rec['result'], task_contracts[task])
                            rec['temporal_task_contract_passed'] = True
                        except ValueError as exc:
                            rec.update(status='failed', error=str(exc), temporal_task_contract_passed=False)
                    records.append(rec)
                updated, report = select_catalog(working, proposal, library, records, schema, material)
                round_receipts.extend(records)
                observations.extend(records)
                if fid not in report['accepted_upsert_ids']:
                    raise ValueError('No source-backed positive execution, or a test failed')
                working = updated
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                errors.append({'function_id': fid, 'stage': stage, 'error': str(exc)[:2000],
                               'candidate': deepcopy(raw),
                               'compilation': audit,
                               'execution': [r for r in round_receipts if r['function_id'] == fid]})
        # A validated function can be reused on more tasks without proposing a
        # new definition. Test those calls against the same G as the candidates.
        known = {f['id'] for f in working}
        for test, task in tests:
            if test['function_id'] in counts:
                continue
            if test['function_id'] not in known:
                errors.append({'function_id': test['function_id'], 'stage': 'test_contract',
                               'error': 'Test references an unknown function'})
                continue
            rec = exercise(client, question_for_task(task), schema, graph, working,
                           [test], round_folder/'cache')[0]
            rec['task'] = task
            if rec['status'] == 'passed' and test.get('expectation') != 'empty':
                try:
                    temporal_contract.require_task_execution(next(f for f in working if f['id'] == test['function_id']),
                                                             rec['result'], task_contracts[task])
                    rec['temporal_task_contract_passed'] = True
                except ValueError as exc:
                    rec.update(status='failed', error=str(exc), temporal_task_contract_passed=False)
            round_receipts.append(rec)
            observations.append(rec)
            if rec['status'] != 'passed':
                errors.append({'function_id': test['function_id'], 'stage': 'execution',
                               'error': rec.get('error', 'Execution failed'), 'execution': [rec]})
        unsupported = [u for u in response['unsupported'] if u['task'] in indices]
        current = {f['id']: s.digest(f) for f in working}
        retained = [r for r in observations if r.get('definition_sha256') == current.get(r['function_id'])]
        complete = {r['task'] for r in retained if r['status'] == 'passed' and
                    useful(r.get('result', {}).get('value')) and r.get('result', {}).get('fact_ids') and
                    next(f for f in working if f['id'] == r['function_id'])['answer_ready']}
        complete -= {r['task'] for r in retained if r['status'] != 'passed'}
        missing = set(indices) - complete - {u['task'] for u in unsupported}
        for task in sorted(missing):
            errors.append({'function_id': '*', 'stage': 'coverage', 'task': task,
                           'error': 'Need an executed complete domain function for this task'})
        pending = errors
        record = {'request_key': key, 'errors': errors, 'execution_tests': round_receipts,
                  'validated_function_ids': sorted(current), 'complete_task_tests': sorted(complete),
                  'unsupported': unsupported}
        s.save(round_folder/'compiled.json', compiled)
        s.save(round_folder/'validation.json', record)
        rounds.append(record)
        if not errors:
            break
    report = {'protocol': 'typed-domain-composition-v1', 'rounds': rounds,
              'validated_function_ids': [f['id'] for f in working], 'pending_functions': pending,
              'complete_task_tests': sorted(complete), 'blocking_tasks': sorted(set(indices)-complete),
              'unsupported': unsupported, 'uses_gold': False, 'uses_em_f1': False}
    s.save(folder/'function_proposal.json', report)
    s.save(folder/'catalog_validation.json', report)
    s.save(folder/'function_tests.json', retained)
    s.save(folder/'functions.json', working)
    return working, retained
