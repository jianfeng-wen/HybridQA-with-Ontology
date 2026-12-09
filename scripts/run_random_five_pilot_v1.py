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


def prepare(output, seed, repair_budget=1):
    output.mkdir(parents=True, exist_ok=True)
    _, questions, _, _ = load_inputs('train')
    # Preserve sequence order for the existing definition-lineage auditor.
    indices = sorted(random.Random(seed).sample(list(range(1, len(questions) + 1)), 5))
    files = protocol()
    for name in ('run_random_five_pilot_v1.py', 'run_prompt_cleanup_pilot_v1.py',
                 'resume_week2_supervisor_v1.py', 'run_week2_with_transport_diagnostics.py'):
        path = ROOT / 'scripts' / name
        files[str(path.relative_to(ROOT))] = sha(path)
    raw = read(PREPARED / 'selection_manifest.json')['raw_inputs_sha256']
    manifest = {'scope': 'five random training questions, sequential shared S/F; not five batch rounds',
                'seed': seed, 'indices': indices, 'execution_order': 'ascending training sequence after random selection', 'initial_S_F': 'empty',
                'questions': [{'sequence': n, 'id': questions[n-1]['id'],
                               'question': questions[n-1]['question']} for n in indices],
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
                                        'results': rows})
    lines = ['# 随机五题试跑', '',
             f"随机种子：{manifest['seed']}；按抽样顺序 {manifest['indices']} 从空S/F逐题训练。",
             '这是训练题上的在线成绩，不代表未见测试题的泛化成绩。', '',
             '| 训练题号 | 修复前EM | 采纳后EM | 采纳后F1 | 复审停止原因 |',
             '|---|---:|---:|---:|---|']
    for n, row in zip(manifest['indices'], rows):
        lines.append(f"| {n} | {row['initial']['em']} | {row['final']['em']} | "
                     f"{row['final']['f1']} | {row.get('review_stop_reason')} |")
    (output / 'report_zh.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run(output, seed, repair_budget=1):
    import msvcrt
    manifest = prepare(output, seed, repair_budget)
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
            prepare(output, seed, repair_budget)
            state.update(status='running', stage='train', attempt=attempt)
            state.pop('error_type', None)
            state.pop('error', None)
            state.pop('failure_receipt', None)
            state.pop('delay_seconds', None)
            save(output / 'run_state.json', state)
            try:
                driver.train(output / 'train', manifest['indices'],
                             round_observer=RoundAudit(output / 'train'),max_joint_repairs=repair_budget)
                prepare(output, seed, repair_budget)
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
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    prepare(args.output, args.seed, args.repair_budget) if args.prepare_only else run(args.output, args.seed, args.repair_budget)
