"""35 sequential question/source updates from EMPTY schema, without FIBO."""
import argparse
from copy import deepcopy
from decimal import Decimal
import hashlib
import importlib
import json
from pathlib import Path
from fibo_hybridqa.dataset_paths import TATQA_ROOT
import sys

from dotenv import dotenv_values

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.sequential_schema_v2 import (Schema, Patch, InstanceGraph, Diagnosis,
    sampled_source, source_material, check_evidence, patch_schema, schema_diff,
    check_graph, quarantine_graph, export_schema, export_graph, invoke, run_agent, save, digest,
    FunctionPatch, KernelPatch, patch_functions, function_diff, test_functions,
    answer_contract, operator_manifest, validate_quantities, run_function)
from validate_schema_pilot import reason
from fibo_hybridqa.source_units import build_graph

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT/'prompts/sequential_schema_v2'
PREPARED = ROOT/'outputs/six_arm_35_15/prepared/train'
RAW = TATQA_ROOT / 'dataset_raw/tatqa_dataset_train.json'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_inputs():
    sources = {x['context_id']: x for x in map(json.loads, (PREPARED/'sources.jsonl').read_text(encoding='utf-8').splitlines())}
    questions = list(map(json.loads, (PREPARED/'questions.jsonl').read_text(encoding='utf-8').splitlines()))
    raw = {x['table']['uid']: x for x in read(RAW)}
    gold = {}
    for spec in read(ROOT/'configs/six_arm_35_15.json')['train']:
        for item in spec['questions']:
            if 'order' in item:
                q, = [q for q in raw[spec['uid']]['questions'] if q['order'] == item['order']]
                gold[item['id']] = {'kind': 'original_tatqa', 'record': q}
            else:
                gold[item['id']] = {'kind': 'diagnostic', 'answer': item['answer']}
    if len(questions) != 35 or len(sources) != 10 or set(gold) != {q['id'] for q in questions}:
        raise ValueError('Original35 questions/10contexts do not match')
    sys.path.insert(0, str(RAW.parents[1]))
    metric = importlib.import_module('tatqa_metric')
    return sources, questions, gold, metric


def score(trace, gold, metric):
    answer = trace.get('answer')
    value = answer.get('value') if answer else None
    if gold['kind'] == 'original_tatqa':
        scorer = metric.TaTQAEmAndF1()
        if value is not None:
            value = [str(x) for x in value] if isinstance(value, list) else str(value)
        scorer(gold['record'], value, '')
        em, f1, _, _ = scorer.get_overall_metric()
    else:
        expected = gold['answer']
        if expected is None:
            em = float(trace.get('abstained') is True)
        else:
            try:
                em = float(value is not None and Decimal(str(value)) == Decimal(str(expected)))
            except Exception:
                em = 0.0
        f1 = em
    return {'em': float(em), 'f1': float(f1), 'reference_kind': gold['kind'], 'answer': answer,
            'abstained': trace.get('abstained', False)}


def semantic_change(diff):
    return any(v['added'] or v['removed'] or v['semantic_modified'] for v in diff.values())


def validate_diagnosis(value, material):
    if value['repair_needed'] != bool(value['schema_issues'] or value['function_issues']):
        raise ValueError('repair_needed must agree with schema/function issues')
    for issue in value['schema_issues'] + value['function_issues']:
        check_evidence(issue['evidence'], material)
    return value


def patch_request(client, prompts, phase, payload, previous, material, cache):
    def validate(value):
        patch_schema(previous, value, material)
        return value
    proposal, key = invoke(client, prompts[phase], payload, Patch, validate, cache)
    return patch_schema(previous, proposal, material), proposal, key


def build_and_answer(client, prompts, folder, question, source, schema, cache, gold, metric, previous_functions, material, feedback=None):
    graph, graph_key, units = build_graph(client, prompts['build'], source, schema, cache)
    save(folder/'source_units.json', units)
    save(folder/'graph.json', {'context_id': source['context_id'], 'schema_sha256': digest(schema),
                             'build_request_key': graph_key, **graph})
    export_graph(schema, graph, folder/'graph.ttl')
    def validate_functions(value):
        patch_functions(previous_functions, value, schema, material)
        return value
    proposal, key = invoke(client, prompts['compose'], {'question': question['question'], 'schema': schema,
        'graph': graph, 'previous_functions': previous_functions, 'previous_feedback': feedback, 'answer_contract': answer_contract()},
        FunctionPatch, validate_functions, cache)
    functions, tests = patch_functions(previous_functions, proposal, schema, material)
    tested, available = test_functions(functions, tests, schema, graph)
    for item in tested:
        item['semantic_status'] = 'not_task_answer_test'
        if item['status']=='passed' and item.get('answers_question'):
            item['semantic_metrics'] = score({'answer': {'kind': item['result']['kind'], 'value': item['result']['value']}}, gold, metric)
            item['semantic_status'] = 'passed' if item['semantic_metrics']['em']==1 else 'failed'
    bad = {t['function_id'] for t in tested if t['semantic_status']=='failed'}
    available = [f for f in available if f['id'] not in bad]
    save(folder/'function_patch.json', {'request_key': key, 'patch': proposal, 'diff': function_diff(previous_functions, functions)})
    save(folder/'functions.json', functions)
    save(folder/'function_tests.json', {'tests': tested, 'available_function_ids': [f['id'] for f in available],
                                       'scope': 'Execution plus supervised correctness for tests explicitly marked answers_question. Non-answer helpers are execution-only.'})
    trace = run_agent(client, prompts['agent'], question['question'], schema, graph, cache, functions=available)
    save(folder/'agent_trace.json', trace)
    metrics = score(trace, gold, metric)
    metrics['graph_quality'] = {'entities': len(graph['entities']), 'object_facts': len(graph['object_facts']),
                                'data_facts': len(graph['data_facts']), 'quarantined': len(graph.get('quarantined', []))}
    metrics['function_quality'] = {'tests_passed': sum(t['status'] == 'passed' for t in tested),
                                   'tests_failed': sum(t['status'] == 'failed' for t in tested),
                                   'available_functions': len(available),
                                   'function_calls': sum(e['action']['action'] == 'call_function' for e in trace['events'])}
    save(folder/'evaluation.json', metrics)
    return graph, trace, metrics, functions, tested



def regression_gate(output, number, schema, functions):
    index = {f['id']: f for f in functions}
    failures = []
    for folder in sorted((output/'questions').glob('*')):
        if not folder.name.isdigit() or int(folder.name)>=number or not (folder/'result.json').exists(): continue
        result = read(folder/'result.json')
        phase = 'repaired' if result.get('schema_repair_adopted') or result.get('function_repair_adopted') else 'initial'
        artifact = folder/phase
        if not (artifact/'function_tests.json').exists(): continue
        graph = read(artifact/'graph.json')
        for test in read(artifact/'function_tests.json')['tests']:
            if test.get('semantic_status')!='passed': continue
            try:
                new = run_function(index[test['function_id']], test['arguments'], schema, graph)
                old = test['result']
                equal = new['value']==old['value']
                if old['kind']=='numeric': equal = Decimal(str(new['value']))==Decimal(str(old['value']))
                if not equal: raise ValueError('previous correct answer changed')
            except (KeyError, ValueError, TypeError) as exc:
                failures.append({'question': folder.name, 'function_id':test['function_id'],'reason':str(exc)[:200]})
    return failures

def one_question(client, prompts, output, number, question, source, previous, material, gold, metric, previous_functions):
    folder = output/'questions'/f'{number:03d}'
    folder.mkdir(parents=True, exist_ok=True)
    checkpoint = folder/'result.json'
    if checkpoint.exists():
        result = read(checkpoint)
        if result['previous_schema_sha256'] != digest(previous) or result['question_id'] != question['id'] or result['previous_functions_sha256'] != digest(previous_functions):
            raise ValueError('Checkpoint does not match sequential schema/question')
        return read(folder/'schema_adopted.json'), read(folder/'functions_adopted.json'), result
    sampled = sampled_source(source)
    save(folder/'input.json', {'question': question, 'sampled_source': sampled, 'previous_schema_sha256': digest(previous)})
    save(folder/'schema_previous.json', previous)
    save(folder/'functions_previous.json', previous_functions)
    current, proposal, key = patch_request(client, prompts, 'draft',
        {'question': question['question'], 'sampled_source': sampled, 'previous_schema': previous,
         'previous_feedback': read(output/'latest_feedback.json') if (output/'latest_feedback.json').exists() else None},
        previous, material, output/'cache')
    save(folder/'draft_patch.json', {'request_key': key, 'patch': proposal})
    save(folder/'schema_draft.json', current)
    export_schema(current, folder/'schema_draft.owl')
    validation = reason(folder/'schema_draft.owl')
    save(folder/'validation_draft.json', validation)
    if validation['status'] != 'passed':
        corrected, patch, key = patch_request(client, prompts, 'draft',
            {'question': question['question'], 'sampled_source': sampled, 'previous_schema': current, 'logical_validation': validation},
            current, material, output/'cache')
        save(folder/'logical_repair_patch.json', {'request_key': key, 'patch': patch})
        current = corrected
        save(folder/'schema_draft.json', current)
        export_schema(current, folder/'schema_draft.owl')
        validation = reason(folder/'schema_draft.owl')
        save(folder/'validation_draft_repaired.json', validation)
        if validation['status'] != 'passed':
            raise ValueError('Draft not logically valid after repair')
    print(f'{number:02d} schema ready: '+str({k: len(v) for k, v in current.items()}), flush=True)
    graph, trace, initial, functions, function_tests = build_and_answer(client, prompts, folder/'initial', question, source, current,
        output/'cache', gold, metric, previous_functions, material,
        read(output/'latest_feedback.json') if (output/'latest_feedback.json').exists() else None)
    draft_failures = regression_gate(output, number, current, functions)
    save(folder/'draft_gate.json', {'accepted':not draft_failures,'failures':draft_failures})
    if draft_failures:
        save(folder/'rejected_draft_snapshot.json', {'schema':current,'functions':functions,
            'graph':graph,'agent_trace':trace,'evaluation':initial,'failures':draft_failures})
        current = deepcopy(previous)
        save(folder/'schema_draft.json',current)
        export_schema(current,folder/'schema_draft.owl')
        save(folder/'validation_draft_after_rejection.json',reason(folder/'schema_draft.owl'))
        graph,trace,initial,functions,function_tests=build_and_answer(client,prompts,folder/'initial',question,source,current,
            output/'cache',gold,metric,previous_functions,material,{'draft_regression_failures':draft_failures})
    diagnosis, key = invoke(client, prompts['judge'],
        {'question': question['question'], 'source': source, 'schema': current, 'graph': graph,
         'functions': functions, 'function_tests': function_tests,
         'agent_trace': trace, 'evaluation': initial, 'answer_contract': answer_contract(), 'training_reference': gold}, Diagnosis,
        lambda x: validate_diagnosis(x, material), output/'cache')
    save(folder/'diagnosis.json', {'request_key': key, **diagnosis})
    final, adopted, repaired = initial, current, False
    adopted_functions, function_repaired = functions, False
    repair_function_diff = None
    repair_diff, repair_rejected = None, None
    if diagnosis['repair_needed']:
        try:
            def validate_kernel(value):
                candidate_schema = patch_schema(current, value['schema_patch'], material)
                patch_functions(functions, value['function_patch'], candidate_schema, material)
                return value
            patch, key = invoke(client, prompts['repair'],
                {'question': question['question'], 'sampled_source': sampled, 'schema': current,
                 'graph': graph, 'functions': functions, 'function_tests': function_tests,
                 'agent_trace': trace, 'diagnosis': diagnosis, 'answer_contract': answer_contract(), 'training_reference': gold}, KernelPatch, validate_kernel, output/'cache')
            candidate = patch_schema(current, patch['schema_patch'], material)
            candidate_functions, candidate_tests = patch_functions(functions, patch['function_patch'], candidate, material)
            repair_diff = schema_diff(current, candidate)
            repair_function_diff = function_diff(functions, candidate_functions)
            save(folder/'repair_patch.json', {'request_key': key, 'patch': patch, 'schema_diff': repair_diff,
                                             'function_diff': repair_function_diff})
            save(folder/'schema_repaired.json', candidate)
            export_schema(candidate, folder/'schema_repaired.owl')
            checked = reason(folder/'schema_repaired.owl')
            save(folder/'validation_repaired.json', checked)
            if checked['status'] != 'passed':
                repair_rejected = 'logical_validation_failed'
            elif candidate == current and candidate_functions == functions:
                repair_rejected = 'no_actual_kernel_change'
            else:
                _, _, revised, revised_functions, _ = build_and_answer(client, prompts, folder/'repaired', question, source,
                    candidate, output/'cache', gold, metric, candidate_functions, material, diagnosis)
                repair_function_diff = function_diff(functions, revised_functions)
                gate_failures = regression_gate(output, number, candidate, revised_functions)
                if revised['em'] < initial['em'] or revised['f1'] < initial['f1']:
                    gate_failures.append({'reason': 'current_question_score_regressed'})
                save(folder/'repair_gate.json', {'accepted': not gate_failures, 'failures': gate_failures,
                    'policy': 'current EM/F1 non-regression + earlier correct task-answer function probes on their isolated original graphs'})
                if gate_failures:
                    repair_rejected = 'training_regression_gate_failed'
                else:
                    adopted, final = candidate, revised
                    adopted_functions = revised_functions
                    repaired = semantic_change(repair_diff)
                    function_repaired = any(repair_function_diff.values())
        except Exception as exc:
            # Preserve valid initial results and a resumable diagnostic. No secrets logged.
            repair_rejected = 'repair_execution_error:'+type(exc).__name__
            save(folder/'repair_error.json', {'error_type': type(exc).__name__, 'detail': str(exc)[:800] if isinstance(exc, ValueError) else None})
    save(folder/'schema_adopted.json', adopted)
    save(folder/'functions_adopted.json', adopted_functions)
    export_schema(adopted, folder/'schema_adopted.owl')
    result = {'sequence': number, 'question_id': question['id'], 'context_id': source['context_id'],
              'previous_schema_sha256': digest(previous), 'adopted_schema_sha256': digest(adopted),
              'previous_functions_sha256': digest(previous_functions), 'adopted_functions_sha256': digest(adopted_functions),
              'initial': initial, 'final': final, 'judge_requested_repair': diagnosis['repair_needed'],
              'qa_score_regressed': bool(final['f1'] < initial['f1'] or final['em'] < initial['em']),
              'schema_repair_adopted': repaired, 'repair_rejected_reason': repair_rejected,
              'function_repair_adopted': function_repaired,
              'draft_changes': schema_diff(previous, current), 'repair_changes': repair_diff,
              'composition_changes': function_diff(previous_functions, functions), 'function_repair_changes': repair_function_diff,
              'adopted_function_count': len(adopted_functions),
              'adopted_counts': {k: len(v) for k, v in adopted.items()}, 'sampled_rows': sampled['sampling']['selected_rows']}
    save(checkpoint, result)
    save(output/'latest_feedback.json', {'question_id': question['id'], 'diagnosis': diagnosis,
                                        'schema_repair_adopted': repaired, 'function_repair_adopted': function_repaired,
                                        'repair_rejected_reason': repair_rejected, 'final_score': final})
    return adopted, adopted_functions, result


def report(output, results, schema, functions):
    summary = {'questions_completed': len(results), 'schema_start': 'empty_no_domain_classes', 'fibo_used': False,
               'initial': {metric: sum(r['initial'][metric] for r in results)/len(results) for metric in ('em', 'f1')},
               'final': {metric: sum(r['final'][metric] for r in results)/len(results) for metric in ('em', 'f1')},
               'judge_requested_repairs': sum(r['judge_requested_repair'] for r in results),
               'adopted_structural_or_semantic_repairs': sum(r['schema_repair_adopted'] for r in results),
               'adopted_function_repairs': sum(r['function_repair_adopted'] for r in results),
               'questions_with_score_regression': sum(r['qa_score_regressed'] for r in results),
               'function_count': len(functions),
               'schema_counts': {k: len(v) for k, v in schema.items()},
               'by_reference_kind': {kind: {'n': len([r for r in results if r['initial']['reference_kind'] == kind]),
                                           **{phase: {metric: sum(r[phase][metric] for r in results if r['initial']['reference_kind'] == kind)/len([r for r in results if r['initial']['reference_kind'] == kind])
                                                       for metric in ('em', 'f1')} for phase in ('initial', 'final')}}
                                     for kind in sorted({r['initial']['reference_kind'] for r in results})},
               'limitations': ['Sequential online training scores; not an independent test or a final-frozen-schema replay.',
                               'Original33 TAT-QA questions plus two existing diagnostic questions.',
                               'Same configured model performs generation, answering and judging; not independent human ontology gold.',
                               'Functions compose the actual local OAK graph operators plus typed source lookup and safe arithmetic; domain schema still model-generated.',
                               'Function tests marked answers_question are checked against training references; helpers only checked for execution, not independent semantic gold.',
                               'One semantic repair attempt; current-question QA and prior correct task-answer function probes gate repairs. Full prior agent+rebuild replay remains unimplemented.',
                               'OWL subset: subclass, typed properties, disjointness and min/max cardinality, not full OAK expressivity.']}
    save(output/'summary.json', summary)
    save(output/'schema_final.json', schema)
    save(output/'functions_final.json', functions)
    export_schema(schema, output/'schema_final.owl')
    lines = ['# 逐题自主Schema构建与修复试验', '',
             '从空Schema开始；每题仅用该题上下文。起草输入为全部行列标题、3行实例和正文。',
             '没有FIBO，也没有预定义领域类、关系或属性。图谱按照当时的Schema从当前完整表文抽取。', '',
             '| 阶段 | 在线训练 EM | 在线训练 F1 |', '|---|---:|---:|']
    for phase in ('initial', 'final'):
        lines.append('| '+phase+' | '+f"{summary[phase]['em']*100:.2f}"+' | '+f"{summary[phase]['f1']*100:.2f}"+' |')
    lines += ['', '完成题数：'+str(len(results))+'；Judge要求修复：'+str(summary['judge_requested_repairs'])+
              '；实际采纳的类/关系/属性/约束语义修复：'+str(summary['adopted_structural_or_semantic_repairs'])+
              '；采纳函数修复：'+str(summary['adopted_function_repairs'])+'。', '',
              '最终结构数量：'+json.dumps(summary['schema_counts'], ensure_ascii=False), '',
              '## 逐题结果', '', '| 题号 | 问题ID | 初次EM | 修复后EM | 采纳本体修复 | 采纳函数修复 |', '|---|---|---:|---:|---|---|']
    for r in results:
        lines.append('| '+' | '.join(map(str, [r['sequence'], r['question_id'], r['initial']['em'], r['final']['em'], r['schema_repair_adopted'], r['function_repair_adopted']]))+' |')
    lines += ['', '## 模型生成的类', '']
    for c in schema['classes']:
        lines.append('- '+c['id']+'（'+c['label']+'）：'+c['description'])
    lines += ['', '## 模型合成的函数', '']
    for f in functions:
        lines.append('- '+f['id']+'：'+f['description'])
    lines += ['', '## 范围与限制', ''] + ['- '+x for x in summary['limitations']]
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    return summary


def run(output, limit):
    sources, questions, gold, metric = load_inputs()
    prompts = {name: (PROMPTS/(name+'.md')).read_text(encoding='utf-8') for name in ('draft', 'build', 'compose', 'agent', 'judge', 'repair')}
    manifest = {'version': 'sequential-schema-v1', 'question_limit': limit, 'source_count': len(sources),
                'ordering': 'original_prepared_train_questions_order', 'fibo_used': False, 'initial_schema': Schema().model_dump(),
                'input_hashes': {str(p.relative_to(ROOT)).replace('\\', '/'): sha(p) for p in
                                 (PREPARED/'questions.jsonl', PREPARED/'sources.jsonl', ROOT/'configs/six_arm_35_15.json')},
                'raw_train_sha256': sha(RAW), 'prompt_hashes': {k: digest(v) for k, v in prompts.items()},
                'sample_policy': 'all_row_headers+column_headers+first_middle_last_3_data_rows+paragraphs',
                'max_semantic_repairs_per_question': 1, 'generic_tools': ['query_graph', 'oak_operator', 'calculate', 'extract_runtime_slots', 'call_function'],
                'adoption_policy': 'source/type/logic checks plus current QA and historical correct function-probe non-regression',
                'build_source_unit_attribution': True, 'model_output_token_cap':16000, 'function_composition': 'actual_local_oak_graph_operators_plus_grounded_lookup_and_safe_arithmetic', 'oak': operator_manifest(), 'answer_contract': answer_contract(), 'joint_schema_function_repair': True,
                'implementation_sha256': sha(Path(__file__)),
                'core_sha256': sha(ROOT/'src/fibo_hybridqa/sequential_schema_v2.py')}
    output.mkdir(parents=True, exist_ok=True)
    existing = output/'manifest.json'
    if existing.exists():
        old = read(existing)
        for key in ('question_limit', 'input_hashes', 'raw_train_sha256', 'prompt_hashes'):
            if old[key] != manifest[key]:
                raise ValueError('Resume inputs/prompts changed: '+key+'; use a fresh output')
        versions = old.get('implementation_history', [{'runner': old['implementation_sha256'], 'core': old['core_sha256']}])
        current_version = {'runner': manifest['implementation_sha256'], 'core': manifest['core_sha256']}
        if current_version not in versions:
            versions.append(current_version)
        old['implementation_history'] = versions
        save(existing, old)
    else:
        save(existing, manifest)
    schema, functions, material, results = Schema().model_dump(), [], {}, []
    env = dict(dotenv_values(ROOT/'.env'))
    env['LLM_MAX_TOKENS'] = '16000'
    client = ModelClient(env)
    try:
        for number, question in enumerate(questions[:limit], 1):
            source = sources[question['context_id']]
            material.update(source_material(source))
            print(f"START {number:02d}/{limit}: {question['id']}", flush=True)
            schema, functions, result = one_question(client, prompts, output, number, question, source, schema, material, gold[question['id']], metric, functions)
            results.append(result)
            save(output/'progress.json', {'completed': len(results), 'current_schema_sha256': digest(schema), 'results': results})
            summary = report(output, results, schema, functions)
            print(f"DONE {number:02d}: EM {result['initial']['em']} -> {result['final']['em']}; schema_repair={result['schema_repair_adopted']}; function_repair={result['function_repair_adopted']}; schema={result['adopted_counts']}; functions={len(functions)}", flush=True)
    finally:
        client.close()
    print('FINISHED '+json.dumps(summary, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=ROOT/'outputs/sequential_schema_35_oak_v3')
    parser.add_argument('--limit', type=int, default=35)
    args = parser.parse_args()
    if not 1 <= args.limit <= 35:
        raise ValueError('limit must be 1..35')
    run(args.output, args.limit)
