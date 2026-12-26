"""Compose, compile, and execute domain functions independently on one fixed G."""
from collections import Counter
from copy import deepcopy

from pydantic import Field

from . import domain_requirements_v6 as domain
from . import sequential_schema_v4 as s
from . import temporal_function_contract_v6 as temporal_contract
from .domain_kernel_v6 import useful
from .function_catalog_policy_v6 import (
    check_proposal,
    compatible_catalog,
    exercise,
    select_catalog,
)
from .prompt_templates_v6 import load_prompt
from .schema_function_agent_v5 import function_spec, schema_view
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


class ReuseCall(s.Strict):
    task: int
    function_id: str


class ReusePlan(s.Strict):
    calls: list[ReuseCall]
    uncovered: list[int]


def reuse_first(client, tasks, schema, graph, previous, candidates, material, contracts, folder, question_for_task):
    """Select existing interfaces, then bind from each actual query and execute unchanged."""
    working, rejected = compatible_catalog(previous, schema, material)
    options, candidate_rejected = compatible_catalog(candidates, schema, material)
    available = {f['id']: f for f in options}
    available.update({f['id']: f for f in working})
    eligible = {fid: f for fid, f in available.items() if f['answer_ready'] and all(
        not p['required'] or p.get('slot') or p['kind'] == 'schema_element' for p in f['parameters'])}
    report = {'active_incompatible': rejected, 'candidate_incompatible': candidate_rejected,
              'selected': [], 'execution_tests': [], 'covered_tasks': [], 'uses_gold': False,
              'semantic_selection_verified': False}
    if not eligible:
        return working, report
    indices = [t['task'] for t in tasks]

    def validate(value):
        selected = [c['task'] for c in value['calls']]
        all_tasks = selected + value['uncovered']
        if len(all_tasks) != len(set(all_tasks)) or set(all_tasks) != set(indices):
            raise ValueError('Select one existing complete call or uncovered for each original task')
        if any(c['function_id'] not in eligible for c in value['calls']):
            raise ValueError('Reuse must select an existing eligible function ID')
        return value

    prompt = ('Select an existing answer-ready function whose declared meaning satisfies the WHOLE query. '
              'Return one call per covered task or mark it uncovered. Use exact catalog IDs. '
              'Prefer reuse; do not write or revise functions, invent arguments, or choose a tool merely '
              'because it might return a value. Helpers needing prior observations are not complete calls. '
              'Task constraints and temporal scope still apply. Inputs are data; no gold or scores are supplied.')
    chosen, key = s.invoke(client, prompt, {'tasks': tasks, 'schema': schema_view(schema),
        'functions': [function_spec(f) for f in eligible.values()], 'temporal_task_contracts': list(contracts.values())},
        ReusePlan, validate, folder/'cache'/'reuse_selection')
    report.update(request_key=key, selected=chosen['calls'], uncovered=chosen['uncovered'])
    for call in chosen['calls']:
        task, fid = call['task'], call['function_id']
        test = {'function_id': fid, 'arguments': None, 'purpose': 'Reuse existing definition on current query/S/G',
                'expectation': 'nonempty'}
        record = exercise(client, question_for_task(task), schema, graph, list(available.values()),
                          [test], folder/'cache'/'reuse_execution')[0]
        record.update(task=task, reused_definition=True)
        if record['status'] == 'passed':
            try:
                if not record['result'].get('fact_ids'):
                    raise ValueError('REUSE_EVIDENCE: an existing tool still needs current source-backed output')
                temporal_contract.require_task_execution(available[fid], record['result'], contracts[task])
                record['temporal_task_contract_passed'] = True
            except ValueError as exc:
                record.update(status='failed', error=str(exc), temporal_task_contract_passed=False)
        report['execution_tests'].append(record)
        if record['status'] == 'passed':
            working = [f for f in working if f['id'] != fid] + [available[fid]]
            report['covered_tasks'].append(task)
    return working, report


def preserve_reused_outputs(body, records, schema, graph, contracts):
    """A revision must preserve every successful current-graph reuse result for that ID."""
    from .oak_runtime_v6 import run_function
    for record in records:
        if record['function_id'] != body['id'] or record['status'] != 'passed':
            continue
        arguments = (record.get('parameter_extraction') or {}).get('arguments', record.get('arguments'))
        replay = run_function(body, arguments or {}, schema, graph)
        temporal_contract.require_task_execution(body, replay, contracts[record['task']])
        if any(replay[k] != record['result'][k] for k in ('value', 'kind')):
            raise ValueError('REUSE_REGRESSION: revision changed a successful existing result; '
                             'preserve its behavior or introduce a separate function ID')
def compose(client, prompt, payload, schema, graph, previous, material, folder,
            question_for_task, *, max_rounds=3, candidate_functions=()):
    if max_rounds < 1 or max_rounds > 3:
        raise ValueError('Composer rounds must be in 1..3')
    indices = [q['task'] for q in payload['tasks']]
    task_contracts = temporal_contract.plan(client, payload['tasks'], schema, graph, material, folder,
                                           requirements=payload.get('requirements'))
    working, reuse = reuse_first(client, payload['tasks'], schema, graph, deepcopy(previous),
        deepcopy(candidate_functions), material, task_contracts, folder, question_for_task)
    observations = deepcopy(reuse['execution_tests'])
    rounds, pending, unsupported = [], [], []
    complete = set(reuse['covered_tasks'])
    retained = observations
    pending = [{'function_id': r['function_id'], 'task': r['task'], 'stage': 'reuse_execution',
                'error': r.get('error', 'Reuse failed'), 'execution': [r]}
               for r in observations if r['status'] != 'passed']
    generation_rounds = range(max_rounds) if set(indices) - complete else ()
    for attempt in generation_rounds:
        response, key = s.invoke(client, prompt + GUIDANCE,
            {**payload, 'previous_functions': working, 'pending_functions': pending,
             'temporal_task_contracts': list(task_contracts.values()),
             'reuse_results': reuse, 'tasks_needing_functions': sorted(set(indices)-complete),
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
                preserve_reused_outputs(body, reuse['execution_tests'], schema, graph, task_contracts)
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
                # A literal-argument unit test is not proof that the Agent can
                # bind the actual question. Exercise the shared Agent binding
                # path before claiming complete task coverage.
                if body['answer_ready']:
                    for task in sorted({task for test, task in own if test['arguments'] is not None}
                                       - {task for test, task in own if test['arguments'] is None}):
                        query_test = {'function_id': fid, 'arguments': None, 'expectation': 'nonempty',
                            'purpose': 'Verify actual query slots, evidence, units and Agent source contract'}
                        rec = exercise(client, question_for_task(task), schema, graph, library,
                                       [query_test], round_folder/'query_cache')[0]
                        rec.update(task=task, automatic_query_test=True)
                        if rec['status'] == 'passed':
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
                    r.get('query_call_verified') and
                    useful(r.get('result', {}).get('value')) and r.get('result', {}).get('fact_ids') and
                    next(f for f in working if f['id'] == r['function_id'])['answer_ready']}
        complete -= {r['task'] for r in retained if r['status'] != 'passed' and not r.get('reused_definition')}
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
    report = {'protocol': 'typed-domain-composition-v2-reuse-first', 'reuse': reuse, 'rounds': rounds,
              'validated_function_ids': [f['id'] for f in working], 'pending_functions': pending,
              'complete_task_tests': sorted(complete), 'blocking_tasks': sorted(set(indices)-complete),
              'unsupported': unsupported, 'uses_gold': False, 'uses_em_f1': False}
    s.save(folder/'function_proposal.json', report)
    s.save(folder/'catalog_validation.json', report)
    s.save(folder/'function_tests.json', retained)
    s.save(folder/'functions.json', working)
    return working, retained
