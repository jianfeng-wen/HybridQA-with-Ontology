"""Seeded five-question sequential pilot; this is not batch-round training."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import random
import re
import shutil
import time
import traceback

from experiment_data_hybridqa_v1 import ROOT, PREPARED, load_inputs, model_roles, read, sha
from round_history_audit_v1 import RoundAudit
from run_prompt_cleanup_pilot_v1 import save, observe_requests
from run_week2_five_groups_v1 import protocol
from resume_week2_supervisor_v1 import retryable
import run_hybridqa_function_v6 as driver


def failure_receipt(output, exc):
    """Keep useful local diagnostics without copying responses or credentials."""
    from dotenv import dotenv_values
    secrets = []
    for name in ('.env', '.env.judge'):
        for key, value in dotenv_values(ROOT / name).items():
            if value and any(word in key.upper() for word in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD')):
                secrets.append(value)
    def redact(value):
        value = str(value)
        for secret in sorted(secrets, key=len, reverse=True):
            value = value.replace(secret, '[REDACTED]')
        value = re.sub(r'(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?\S+', r'\1[REDACTED]', value)
        return value[:2400]
    last_event = {}
    path = output / 'request_events.jsonl'
    if path.exists():
        import json
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    last_event = json.loads(line)
                except ValueError:
                    continue
    row = {'status': 'experiment_incomplete', 'error_type': type(exc).__name__,
           'detail': redact(exc), 'last_request_stage': last_event.get('stage'),
           'last_request_status': last_event.get('status'),
           'response_cache_path': getattr(exc, 'cache_path', None),
           'request_key': getattr(exc, 'request_key', None),
           'frames': [{'file': frame.filename, 'line': frame.lineno, 'function': frame.name}
                      for frame in traceback.extract_tb(exc.__traceback__)]}
    save(output / 'failure_receipt.json', row)
    return row


def prepare(output, seed, repair_budget=1, count=5, exclude=(), evidence_config=None,
            indices=None, environment_overrides=None):
    output.mkdir(parents=True, exist_ok=True)
    _, questions, _, _ = load_inputs('train')
    # Preserve sequence order for the existing definition-lineage auditor.
    eligible = [n for n in range(1, len(questions) + 1) if n not in exclude]
    if not 1 <= count <= len(eligible):
        raise ValueError('Question count must fit the eligible training pool')
    if indices:
        if len(set(indices)) != len(indices) or any(n not in eligible for n in indices):
            raise ValueError('Fixed indices must be unique eligible training sequences')
        selected_indices = sorted(indices)
        selection_mode = 'fixed_stratified'
        count = len(selected_indices)
    else:
        selected_indices = sorted(random.Random(seed).sample(eligible, count))
        selection_mode = 'seeded_random'
    files = protocol()
    for name in ('run_random_five_pilot_v1.py', 'run_prompt_cleanup_pilot_v1.py',
                 'resume_week2_supervisor_v1.py', 'run_week2_with_transport_diagnostics.py'):
        path = ROOT / 'scripts' / name
        files[str(path.relative_to(ROOT))] = sha(path)
    raw = read(PREPARED / 'selection_manifest.json')['raw_inputs_sha256']
    manifest = {'scope': f'{count} {selection_mode} training questions, sequential shared S/F; not batch-round training',
                'selection_mode': selection_mode, 'seed': seed,
                'indices': selected_indices,
                'execution_order': 'ascending training sequence',
                'initial_S_F': 'empty',
                'excluded_indices': sorted(set(exclude)), 'sample_count': count,
                'runtime_environment': driver.safe_training_environment(environment_overrides),
                'candidate_evidence': evidence_config or {'enabled': False},
                'questions': [{'sequence': n, 'id': questions[n-1]['id'],
                               'question': questions[n-1]['question']} for n in selected_indices],
                'model_roles': model_roles(), 'max_joint_repairs_per_question': repair_budget,
                'transport_attempts': 3, 'transport': 'SSE streaming',
                'slot_grounding': 'complete_field_vocab_enum_max32_total4096chars',
                'implementation_sha256': files, 'raw_inputs_sha256': raw,
                'selection_manifest_sha256': sha(PREPARED / 'selection_manifest.json')}
    path = output / 'pilot_manifest.json'
    if path.exists() and read(path) != manifest:
        raise ValueError('Pilot protocol changed; use a new output directory')
    if not all(sha(Path(p)) == h for p, h in raw.items()):
        raise ValueError('Raw input hashes changed')
    save(path, manifest)
    for relative, digest in files.items():
        target = output / 'implementation_snapshot' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and sha(target) != digest:
            raise ValueError('Implementation snapshot changed')
        shutil.copy2(ROOT / relative, target)
    return manifest


def report(output, manifest):
    rows = [read(output / 'train/questions' / f'{n:03d}' / 'result.json')
            for n in manifest['indices']]
    metrics = {stage: {'correct': sum(r[stage]['em'] == 1 for r in rows),
                       'em': sum(r[stage]['em'] for r in rows) / len(rows),
                       'f1': sum(r[stage]['f1'] for r in rows) / len(rows)}
               for stage in ('initial', 'final')}
    save(output / 'pilot_results.json', {'indices': manifest['indices'], 'metrics': metrics,
                                        'candidate_evidence_statuses': {str(r['sequence']): {
                                            'audit':r.get('candidate_evidence_status','disabled'),
                                            'decision':r.get('candidate_evidence_decision'),
                                            'ranking':r.get('candidate_ranking_status'),
                                            'task_assessment':r.get('task_assessment_verdict')} for r in rows},
                                        'results': rows})
    fixed = manifest.get('selection_mode') == 'fixed_stratified'
    lines = [f"# {'固定分层' if fixed else '随机'}{len(manifest['indices'])}题试跑", '',
             (f"固定题号：{manifest['indices']}；" if fixed
              else f"随机种子：{manifest['seed']}；")
             + "从空S/F按训练序号逐题执行。",
             '这是训练题上的在线成绩，不代表未见测试题的泛化成绩。', '',
             '| 训练题号 | 修复前EM | 采纳后EM | 采纳后F1 | 复审停止原因 |',
             '|---|---:|---:|---:|---|']
    for n, row in zip(manifest['indices'], rows):
        lines.append(f"| {n} | {row['initial']['em']} | {row['final']['em']} | "
                     f"{row['final']['f1']} | {row.get('review_stop_reason')} |")
    lines += ['', '候选证据接入状态（disabled/not_applicable/completed等）及排序是否实际执行，见pilot_results.json的candidate_evidence_statuses；审核通过不等于官方答对。']
    (output / 'report_zh.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run(output, seed, repair_budget=1, count=5, exclude=(), evidence_config=None,
        indices=None, environment_overrides=None):
    import msvcrt
    manifest = prepare(output, seed, repair_budget, count, exclude, evidence_config,
                       indices, environment_overrides)
    with (output / 'pilot.lock').open('a+b') as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        observe_requests(output)
        state = {'pid': os.getpid(), 'indices': manifest['indices'],
                 'started_at': datetime.now().astimezone().isoformat()}
        for attempt in range(1, 4):
            prepare(output, seed, repair_budget, count, exclude, evidence_config,
                    indices, environment_overrides)
            state.update(status='running', stage='train', attempt=attempt)
            state.pop('error_type', None)
            state.pop('error', None)
            state.pop('failure_receipt', None)
            state.pop('delay_seconds', None)
            save(output / 'run_state.json', state)
            try:
                driver.train(output / 'train', manifest['indices'],
                             round_observer=RoundAudit(output / 'train'),max_joint_repairs=repair_budget,
                             evidence_config=evidence_config,
                             environment_overrides=environment_overrides)
                prepare(output, seed, repair_budget, count, exclude, evidence_config,
                        indices, environment_overrides)
                RoundAudit(output / 'train').verify()
                report(output, manifest)
                state.update(status='completed', stage='report', ended_at=datetime.now().astimezone().isoformat())
                save(output / 'run_state.json', state)
                return
            except Exception as exc:
                failure = failure_receipt(output, exc)
                state.update(status='stopped', error_type=type(exc).__name__,
                             error=failure['detail'], failure_receipt='failure_receipt.json')
                recovery = retryable({'status': 'stopped', 'error_type': type(exc).__name__, 'error': str(exc)}) and attempt < 3
                if recovery:
                    state.update(status='waiting_to_retry', delay_seconds=60 * attempt)
                save(output / 'run_state.json', state)
                if not recovery:
                    raise RuntimeError('Pilot stopped; inspect run_state and stage artifacts') from None
                time.sleep(60 * attempt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=20261209)
    parser.add_argument('--repair-budget',type=int,choices=range(1,6),default=1)
    parser.add_argument('--count', type=int, default=5)
    parser.add_argument('--exclude', type=int, nargs='*', default=[])
    parser.add_argument('--indices', type=int, nargs='*', default=[])
    parser.add_argument('--build-mode', choices=['single','chunked'], default=None)
    parser.add_argument('--pairwise-mode', choices=['on','off'], default=None)
    parser.add_argument('--candidate-evidence', action='store_true')
    parser.add_argument('--reranker-cache', type=Path, default=ROOT/'work/q33_evidence_trial/model_cache')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    evidence_config = None
    if args.candidate_evidence:
        from fibo_hybridqa.candidate_review_v6 import configuration
        evidence_config = configuration(args.reranker_cache)
    environment_overrides = {'FUNCTION_REGISTRY_MODE': 'current_graph'}
    if args.build_mode:
        environment_overrides['BUILD_MODE'] = args.build_mode
    if args.pairwise_mode:
        environment_overrides['ENTITY_PAIRWISE_MODE'] = args.pairwise_mode
    if args.prepare_only:
        prepare(args.output, args.seed, args.repair_budget, args.count,
                args.exclude, evidence_config, args.indices, environment_overrides)
    else:
        run(args.output, args.seed, args.repair_budget, args.count,
            args.exclude, evidence_config, args.indices, environment_overrides)
