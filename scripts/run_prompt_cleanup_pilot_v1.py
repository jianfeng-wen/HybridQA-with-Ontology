"""Two-question pilot for revised prompts; separate immutable output and receipts."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import shutil
import time

from experiment_data_hybridqa_v1 import ROOT, PREPARED, load_inputs, model_roles, read, sha
from round_history_audit_v1 import RoundAudit
from run_week2_five_groups_v1 import protocol
import run_hybridqa_function_v6 as driver
from run_week2_with_transport_diagnostics import install
from resume_week2_supervisor_v1 import retryable

DEFAULT = ROOT / 'outputs/prompt_v6_cleanup_smoke_q01_q02_v3_review'


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def prepare(output):
    output.mkdir(parents=True, exist_ok=True)
    files = protocol()
    files[str(Path(__file__).relative_to(ROOT))] = sha(Path(__file__))
    manifest = {'scope': 'two-question sequential training pilot, not full benchmark',
                'indices': [1, 2], 'initial_S_F': 'empty', 'model_roles': model_roles(),
                'implementation_sha256': files, 'git_queried': False, 'transport': 'SSE streaming; complete terminal and usage required',
                'selection_manifest_sha256': sha(PREPARED / 'selection_manifest.json'),
                'max_joint_repairs_per_round': 1, 'transport_attempts': 3,
                'raw_inputs_sha256': read(PREPARED / 'selection_manifest.json')['raw_inputs_sha256']}
    path = output / 'pilot_manifest.json'
    if path.exists() and read(path) != manifest:
        raise ValueError('Pilot protocol changed; choose a new directory')
    load_inputs('train')
    if not all(sha(Path(p)) == h for p, h in manifest['raw_inputs_sha256'].items()):
        raise ValueError('Raw input hashes changed')
    save(path, manifest)
    for relative in files:
        target = output / 'implementation_snapshot' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and sha(target) != files[relative]:
            raise ValueError('Pilot snapshot changed')
        shutil.copy2(ROOT / relative, target)
    return manifest


def observe_requests(output):
    from fibo_hybridqa.model_client_v4 import ModelClient
    install(output / 'transport_diagnostics.jsonl')
    base = ModelClient.complete
    stages = {hashlib.sha256(p.read_text(encoding='utf-8').encode('utf-8')).hexdigest(): p.stem
              for p in (ROOT / 'prompts/function_pipeline_hybridqa_v6').glob('*.md')}

    def complete(self, system, value):
        started = time.monotonic()
        stage = stages.get(hashlib.sha256(system.encode('utf-8')).hexdigest(), 'runtime_slots')
        def event(status, **extra):
            row = {'time': datetime.now().astimezone().isoformat(), 'stage': stage,
                   'model': self.env.get('OPENAI_MODEL'), 'status': status, **extra}
            with (output / 'request_events.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        event('started')
        print('REQUEST', stage, self.env.get('OPENAI_MODEL'), flush=True)
        try:
            text, usage, finish = base(self, system, value)
            event('completed', elapsed_seconds=round(time.monotonic() - started, 3),
                  usage=usage, finish_reason=finish)
            print('RESPONSE', stage, finish, round(time.monotonic() - started, 1), 'seconds', flush=True)
            return text, usage, finish
        except Exception as exc:
            event('failed', elapsed_seconds=round(time.monotonic() - started, 3), error_type=type(exc).__name__)
            raise
    ModelClient.complete = complete


def report(output):
    _, questions, gold, _ = load_inputs('train')
    rows = []
    for n in (1, 2):
        folder = output / 'train/questions' / f'{n:03d}'
        result = read(folder / 'result.json')
        schema = read(folder / 'schema_adopted.json')
        graph = read(folder / 'graph_adopted.json')
        body = [fact for kind in ('object_facts', 'data_facts') for fact in graph[kind]
                if any(':passage:' in ev['source_id'] for ev in fact['evidence'])]
        previous = read(ROOT / 'outputs/hybridqa_week2_exp2_35_15_v2_output64k/train/questions' / f'{n:03d}' / 'result.json')
        rows.append({'sequence': n, 'question': questions[n-1]['question'], 'reference': gold[questions[n-1]['id']],
                     'before': result['initial'], 'after': result['final'],
                     'old_before': previous['initial'], 'old_after': previous['final'],
                     'classes': len(schema['classes']), 'entities': len(graph['entities']),
                     'object_facts': len(graph['object_facts']), 'data_facts': len(graph['data_facts']),
                     'body_supported_predicates': dict(Counter(f['predicate'] for f in body)),
                     'ontology_review_passed': result.get('ontology_review_passed'),
                     'review_stop_reason': result.get('review_stop_reason'),
                     'functions': result['committed_functions'], 'runtime_blockers': result['runtime_blockers']})
    save(output / 'pilot_results.json', rows)
    lines = ['# 新提示两题试跑', '', '仅第1、2题顺序训练，从空S/F开始；不代表35/15总体结果。', '',
             '| 题号 | 原修复前EM | 原采纳后EM | 新修复前EM | 新采纳后EM | 节点 | 关系 | 数据事实 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|']
    for row in rows:
        lines.append('| ' + ' | '.join(str(v) for v in (row['sequence'], row['old_before']['em'], row['old_after']['em'],
                     row['before']['em'], row['after']['em'], row['entities'], row['object_facts'], row['data_facts'])) + ' |')
    lines += ['', '答案、标准答案、正文证据支持的谓词及运行时阻塞见pilot_results.json。',
              '正文证据数量不等于完整性证明；是否改善须结合函数测试、图事实和实际Agent轨迹核查。']
    (output / 'report_zh.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run(output):
    prepare(output)
    with (output / 'pilot.lock').open('a+b') as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'0'); lock.flush()
        lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        observe_requests(output)
        state = {'pid': os.getpid(), 'indices': [1, 2], 'started_at': datetime.now().astimezone().isoformat()}
        for attempt in range(1, 4):
            prepare(output)
            state.update(status='running', stage='train', attempt=attempt)
            state.pop('error', None); state.pop('error_type', None)
            save(output / 'run_state.json', state)
            try:
                driver.train(output / 'train', [1, 2], round_observer=RoundAudit(output / 'train'))
                prepare(output)
                RoundAudit(output / 'train').verify()
                report(output)
                state.update(status='completed', stage='report')
                save(output / 'run_state.json', state)
                return
            except Exception as exc:
                from experiment_data_hybridqa_v1 import role_environment
                message = str(exc)
                for role in ('main', 'judge'):
                    message = message.replace(role_environment(role)['OPENAI_API_KEY'], '[REDACTED]')
                state.update(status='stopped', error_type=type(exc).__name__, error=message[:2000])
                recover = retryable(state) and attempt < 3
                if recover:
                    state.update(status='waiting_to_retry', delay_seconds=60 * attempt)
                save(output / 'run_state.json', state)
                if not recover:
                    raise RuntimeError('Pilot stopped; inspect run_state.json and transport_diagnostics.jsonl') from None
                time.sleep(60 * attempt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=DEFAULT)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    prepare(args.output) if args.prepare_only else run(args.output)
