"""Evaluate the test-time Schema/Graph coverage gate on the 15 saved questions.

saved   : reuse each saved schema.json/graph.json, run only requirements+coverage,
          and reuse the recorded agent trace to cost the gate without re-answering.
rebuild : from the frozen base Schema, patch -> coverage gate (one retry with gap
          feedback) -> build graph -> instance gate -> answer. No historical
          artifact and no frozen function is modified.
"""
import argparse
from copy import deepcopy
from pathlib import Path

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.event_scope_v6 import (ScopedPatch, repeated_date_clauses,
                                          split_scoped_events, validate_scopes)
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from fibo_hybridqa.requirements_v6 import analyze
from fibo_hybridqa.schema_coverage_gate_v6 import (decide, gap_feedback, instance_gaps,
                                                   map_coverage, summary)
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, role_environment, score
import run_event_overlay_v6 as overlay
import run_hybridqa_function_v6 as d

BASE = ROOT / 'outputs/neighborhood15_20261212_v1'
REPLAY = ROOT / 'outputs/projection15_agent_replay_20261212_v3'
HOLDOUT = ROOT / 'outputs/schema_generalization_full35_test15_seed20261210_v1/holdout'
GATE_PROMPT = ROOT / 'prompts/schema_coverage_gate_v6.md'
RETRY_SUFFIX = ("""
The previous additive patch still left these required question needs unrealizable.
Add only the missing vocabulary, with the same evidence rules, so that every listed
need becomes expressible; keep all existing IDs and the other joins. previous_gaps:
""")


def gate_prompt():
    return GATE_PROMPT.read_text(encoding='utf-8')


def coverage_gate(client, question, source, schema, graph, cache):
    """Requirements -> coverage mapping -> Schema decision -> instance gaps."""
    ps = d.prompts()
    requirements, key = analyze(client, ps['requirements'], d.TASK_DESCRIPTION, question, source,
                                cache / 'requirements')
    coverage, coverage_key = map_coverage(client, gate_prompt(), question, requirements, schema,
                                          cache / 'coverage')
    decision = decide(requirements, schema, coverage)
    gaps = instance_gaps(schema, graph, decision) if graph else []
    return {'requirements': requirements, 'requirements_request_key': key,
            'coverage': coverage, 'coverage_request_key': coverage_key,
            'decision': decision, 'instance_gaps': gaps,
            'gate': summary(decision, gaps)}


def abstain(score_kind):
    return {'em': 0.0, 'f1': 0.0, 'reference_kind': 'hybridqa', 'answer': None,
            'abstained': True, 'score_kind': score_kind}


def saved(args):
    sources, questions, gold, metric = load_inputs('test')
    recorded = {row['n']: row for row in read(args.replay / 'summary.json')['results']}
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    client = ModelClient(role_environment('main'))
    rows = []
    try:
        for row in read(args.baseline / 'summary.json')['results']:
            n = row['n']
            folder = ROOT / 'outputs' / row['source'] / f'{n:03d}'
            schema = read(folder / 'schema.json')
            graph = read(folder / 'graph.json')
            question = questions[n - 1]
            gate = coverage_gate(client, question['question'], sources[question['context_id']],
                                 schema, graph, out / f'{n:03d}' / 'cache')
            past = recorded[n]
            s.save(out / f'{n:03d}' / 'gate.json',
                   {'question_id': question['id'], **gate,
                    'recorded_outcome': {'em': past['em'], 'f1': past['f1'],
                                         'abstained': past['abstained'], 'turns': past['turns'],
                                         'reason': past['reason']}})
            stopped = bool(gate['gate']['stopped_before_answer'])
            rows.append({'n': n, 'question_id': question['id'], 'question': question['question'],
                         'gate': gate['gate'],
                         'recorded': {'em': past['em'], 'f1': past['f1'], 'turns': past['turns'],
                                      'abstained': past['abstained'], 'reason': past['reason']},
                         'counterfactual': {'em': 0.0, 'f1': 0.0, 'turns': 0} if stopped else
                                           {'em': past['em'], 'f1': past['f1'], 'turns': past['turns']},
                         'would_lose_points': bool(stopped and past['em'] > 0)})
            payload = {'mode': 'saved', 'agent_rerun': False,
                       'note': 'Gate decisions use each question saved extended Schema/Graph; '
                               'the agent was not re-run, recorded traces cost the counterfactual.',
                       'completed': len(rows), 'results': rows,
                       'stopped': [r['n'] for r in rows if r['gate']['stopped_before_answer']],
                       'schema_blocked': [r['n'] for r in rows if r['gate']['blocked']],
                       'instance_blocked': [r['n'] for r in rows
                                            if r['gate']['instance_gaps'] and not r['gate']['blocked']],
                       'recorded_em': sum(r['recorded']['em'] for r in rows) / len(rows),
                       'recorded_f1': sum(r['recorded']['f1'] for r in rows) / len(rows),
                       'gated_em': sum(r['counterfactual']['em'] for r in rows) / len(rows),
                       'gated_f1': sum(r['counterfactual']['f1'] for r in rows) / len(rows),
                       'recorded_turns': sum(r['recorded']['turns'] for r in rows),
                       'gated_turns': sum(r['counterfactual']['turns'] for r in rows),
                       'lost_points': [r['n'] for r in rows if r['would_lose_points']]}
            s.save(out / 'summary.json', payload)
            print('Q', n, 'blocked', payload['schema_blocked'], 'instance',
                  payload['instance_blocked'], 'stopped', payload['stopped'], flush=True)
    finally:
        client.close()
    return read(out / 'summary.json')


def patch_once(client, question, source, material, sample, base, cache, clauses, feedback):
    ps = d.prompts()
    prompt = overlay.patch_prompt(ps) + (RETRY_SUFFIX + feedback if feedback else '')
    ids = {e['id'] for group in base.values() for e in group}
    payload = dict(previous_schema=base, sampled_source=sample, question=question,
                   required_event_evidence=clauses)
    if feedback:
        payload['previous_gaps'] = feedback

    def check(proposal):
        proposal = deepcopy(proposal)
        events = proposal.pop('repeated_events')
        if clauses and not events:
            raise ValueError('Multiple dated roles found. Declare the independent event and repeated_events composite key.')
        proposal['constraints_upsert'] = []
        if proposal['remove_ids']:
            raise ValueError('No removals')
        for group in base:
            for element in proposal[group + '_upsert']:
                if element['id'] in ids:
                    raise ValueError('Omit existing ID ' + element['id'])
                s.check_evidence(element['evidence'], s.source_material(source))
        validate_scopes(d.policy.patch_schema(base, proposal, material, sample), events)
        return dict(proposal, repeated_events=events)
    return s.invoke(client, prompt, payload, ScopedPatch, check, cache)


def rebuild_one(client, n, question, source, material, base, functions, cache, output, gold, metric, policy='strict'):
    ps = d.prompts()
    folder = output / f'{n:03d}'
    sample = d.sampled_source(source)
    clauses = repeated_date_clauses(question['question'], source)
    requirements, _ = analyze(client, ps['requirements'], d.TASK_DESCRIPTION, question['question'],
                              source, cache / 'requirements')
    s.save(folder / 'requirements.json', requirements)
    s.save(folder / 'scope_triggers.json', clauses)
    attempts = []
    decision = None
    schema = None
    for attempt in range(2):
        feedback = gap_feedback(requirements, decision) if attempt else None
        patch, key = patch_once(client, question['question'], source, material, sample, base,
                                cache, clauses, feedback)
        events = patch['repeated_events']
        clean = {group: values for group, values in patch.items() if group != 'repeated_events'}
        schema = d.policy.patch_schema(base, clean, material, sample)
        logical = d.schema_logic(schema, folder / f'logic_{attempt}')
        coverage, coverage_key = map_coverage(client, gate_prompt(), question['question'],
                                              requirements, schema, cache / 'coverage')
        decision = decide(requirements, schema, coverage)
        attempts.append({'attempt': attempt, 'request_key': key, 'coverage_request_key': coverage_key,
                         'feedback': feedback, 'patch': clean, 'repeated_events': events,
                         'schema_sha256': s.digest(schema), 'owl_logic': logical,
                         'added': {group: len(clean[group + '_upsert']) for group in base},
                         'coverage': coverage, 'decision': decision,
                         'gate': summary(decision, [])})
        if logical and not decision['blocked']:
            break
        if attempt:
            break
    s.save(folder / 'patch_attempts.json', attempts)
    schema_stop = decision['blocked'] and policy in ('strict', 'schema-only')
    if not attempts[-1]['owl_logic'] or schema_stop:
        status = 'stopped_by_schema_gate' if schema_stop else 'stopped_by_owl_gate'
        result = {'sequence': n, 'question_id': question['id'], 'status': status,
                  'metrics': abstain(status), 'turns': 0, 'build_called': False,
                  'gate': summary(decision, []), 'attempts': len(attempts)}
        s.save(folder / 'result.json', result)
        return result
    s.save(folder / 'schema.json', schema)
    graph, _, units = d.build_graph(client, overlay.build_prompt(ps), source, schema, cache / 'build')
    graph = split_scoped_events(graph, attempts[-1]['repeated_events'], source)
    s.save(folder / 'graph.json', graph)
    s.save(folder / 'units.json', units)
    gaps = instance_gaps(schema, graph, decision)
    s.save(folder / 'gate.json', {'decision': decision, 'instance_gaps': gaps,
                                  'gate': summary(decision, gaps)})
    if gaps and policy == 'strict':
        result = {'sequence': n, 'question_id': question['id'], 'status': 'stopped_by_instance_gate',
                  'metrics': abstain('instance_gap'), 'turns': 0, 'build_called': True,
                  'gate': summary(decision, gaps), 'attempts': len(attempts)}
        s.save(folder / 'result.json', result)
        return result
    trace = run_agent(client, ps['agent'], question['question'], deepcopy(schema), deepcopy(graph),
                      cache / 'agent', max_turns=8, functions=deepcopy(functions), mode='hybrid',
                      neighborhood=True)
    s.save(folder / 'trace.json', trace)
    result = {'sequence': n, 'question_id': question['id'], 'status': 'answered',
              'metrics': score(trace, gold[question['id']], metric),
              'turns': len(trace.get('events', [])), 'abstained': trace.get('abstained'),
              'reason': trace.get('reason'), 'build_called': True,
              'gate': summary(decision, gaps), 'attempts': len(attempts)}
    s.save(folder / 'result.json', result)
    return result


def rebuild(args):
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
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    s.save(out / 'plan.json', {'mode': 'rebuild', 'baseline': str(BASE), 'holdout': str(HOLDOUT),
                               'indices': args.indices, 'schema_sha256': s.digest(base),
                               'functions_sha256': s.digest(functions), 'turns': 8,
                               'mode_agent': 'hybrid', 'neighborhood': True,
                               'gate': 'requirements+coverage before build; one retry with gap feedback; '
                                       'instance gate after build'})
    client = ModelClient(role_environment('main'))
    rows = []
    try:
        for n in args.indices:
            question = questions[n - 1]
            source = sources[question['context_id']]
            material = {**material_pool, **s.source_material(source)}
            print('REBUILD', n, flush=True)
            try:
                row = rebuild_one(client, n, question, source, material, base, functions,
                                  out / f'{n:03d}' / 'cache', out, gold, metric, args.policy)
            except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, RuntimeError) as exc:
                row = {'sequence': n, 'question_id': question['id'], 'status': 'patch_pipeline_error',
                       'metrics': abstain('patch_pipeline_error'), 'turns': 0, 'build_called': False,
                       'error_type': type(exc).__name__, 'error': str(exc)[:1200]}
                s.save(out / f'{n:03d}' / 'error.json', row)
            row['question'] = question['question']
            row['gold'] = gold[question['id']]['answer_text']
            s.save(out / f'{n:03d}' / 'result.json', row)
            rows.append(row)
            s.save(out / 'summary.json', {'mode': 'rebuild', 'completed': len(rows),
                                          'expected': len(args.indices), 'results': rows,
                                          'em': sum(r['metrics']['em'] for r in rows) / len(rows),
                                          'f1': sum(r['metrics']['f1'] for r in rows) / len(rows)})
            print('Q', n, row['status'], 'em', row['metrics']['em'], 'turns', row['turns'], flush=True)
    finally:
        client.close()
    return read(out / 'summary.json')


def main():
    parser = argparse.ArgumentParser(description='Evaluate the test-time Schema/Graph coverage gate')
    parser.add_argument('mode', choices=['saved', 'rebuild'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--indices', type=int, nargs='+', default=list(range(1, 16)))
    parser.add_argument('--baseline', type=Path, default=BASE)
    parser.add_argument('--replay', type=Path, default=REPLAY)
    parser.add_argument('--policy', choices=['strict', 'schema-only', 'warn'], default='strict')
    args = parser.parse_args()
    payload = saved(args) if args.mode == 'saved' else rebuild(args)
    if args.mode == 'saved':
        print('SAVED', {k: payload[k] for k in ('stopped', 'schema_blocked', 'instance_blocked',
                                               'recorded_em', 'recorded_f1', 'gated_em', 'gated_f1',
                                               'recorded_turns', 'gated_turns', 'lost_points')})
    else:
        print('REBUILD', payload['completed'], '/', payload['expected'], payload['em'], payload['f1'])


if __name__ == '__main__':
    main()
