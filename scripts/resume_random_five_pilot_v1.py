"""Continue verified training state in a new version; score only remaining tasks."""
import argparse
from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path
import shutil
import time

from experiment_data_hybridqa_v1 import ROOT, load_inputs, model_roles, read, sha
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.schema_policy_v6 import Schema
from round_history_audit_v1 import RoundAudit
from run_week2_five_groups_v1 import protocol
from run_prompt_cleanup_pilot_v1 import save, observe_requests
from run_random_five_pilot_v1 import failure_receipt
from resume_week2_supervisor_v1 import retryable
import run_hybridqa_function_v6 as driver


def checkpoint(source):
    manifest = read(source/'pilot_manifest.json')
    indices = manifest['indices']
    RoundAudit(source/'train').verify()
    for relative, digest in manifest['implementation_sha256'].items():
        if sha(source/'implementation_snapshot'/relative) != digest:
            raise ValueError('Parent implementation snapshot changed: '+relative)
    for name, digest in manifest['raw_inputs_sha256'].items():
        if sha(Path(name)) != digest:
            raise ValueError('Parent raw data changed')
    sources, questions, _, _ = load_inputs('train')
    baseline = source/'initial_state.json'
    if baseline.exists():
        state = read(baseline)
        if s.digest(state) != manifest['initial_state_sha256']:
            raise ValueError('Parent initial state changed')
    else:
        state = {'schema': Schema().model_dump(), 'functions': [], 'material': {},
                 'probes': [], 'diagnoses': [], 'origins': {}, 'completed_indices': []}
    state = deepcopy(state)
    completed = list(state['completed_indices'])
    prefix = indices[:len(completed)]
    if prefix != completed:
        raise ValueError('Inherited questions are not a prefix of the original selection')
    records = {}
    gap = False
    for n in indices[len(completed):]:
        folder = source/'train/questions'/f'{n:03d}'
        path = folder/'result.json'
        if not path.exists():
            gap = True
            continue
        if gap:
            raise ValueError('Completed checkpoints after an incomplete question')
        result = read(path)
        if (result['previous_schema_sha256'] != s.digest(state['schema'])
                or result['previous_functions_sha256'] != s.digest(state['functions'])):
            raise ValueError('Broken parent checkpoint chain at '+str(n))
        state['schema'] = read(folder/'schema_adopted.json')
        state['functions'] = read(folder/'functions_adopted.json')
        state['probes'].extend(read(folder/'new_probes.json'))
        state['diagnoses'].append(read(folder/'diagnosis_final.json'))
        state['material'].update(s.source_material(sources[questions[n-1]['context_id']]))
        for kind, items in {**state['schema'], 'functions': state['functions']}.items():
            for item in items:
                state['origins'].setdefault(kind+':'+item['id'], {'first_round': n})
        completed.append(n)
        records[str(n)] = sha(path)
    remaining = indices[len(completed):]
    if not completed or not remaining:
        raise ValueError('Need a completed prefix and at least one remaining question')
    state['completed_indices'] = completed
    return manifest, state, remaining, records


def prepare(output, source):
    output, source = output.resolve(), source.resolve()
    if output == source or source in output.parents or output in source.parents:
        raise ValueError('Continuation must have a separate output directory')
    old, state, remaining, records = checkpoint(source)
    evidence_config=old.get('candidate_evidence') or {'enabled':False}
    if evidence_config.get('enabled'):
        from fibo_hybridqa.candidate_review_v6 import configuration
        if configuration(evidence_config['cache_dir'])!=evidence_config:
            raise ValueError('Parent evidence model/configuration changed; do not silently alter continuation')
    files = protocol()
    for name in ('resume_random_five_pilot_v1.py', 'run_random_five_pilot_v1.py',
                 'run_prompt_cleanup_pilot_v1.py', 'resume_week2_supervisor_v1.py',
                 'run_week2_with_transport_diagnostics.py'):
        path = ROOT/'scripts'/name
        files[str(path.relative_to(ROOT))] = sha(path)
    manifest = {'scope': 'versioned continuation; only remaining questions scored in this segment',
        'indices': old['indices'], 'seed': old['seed'], 'remaining_indices': remaining,
        'inherited_indices': state['completed_indices'], 'parent_output': str(source),
        'parent_manifest_sha256': sha(source/'pilot_manifest.json'), 'parent_result_sha256': records,
        'initial_state_sha256': s.digest(state), 'implementation_sha256': files,
        'raw_inputs_sha256': old['raw_inputs_sha256'], 'model_roles': model_roles(),
        'score_policy': 'No inherited scores included in segment EM/F1; historical results are not rerun results',
        'transport_attempts': 3, 'max_joint_repairs_per_question': old.get('max_joint_repairs_per_question',1),
        'candidate_evidence':evidence_config}
    output.mkdir(parents=True, exist_ok=True)
    path = output/'pilot_manifest.json'
    if path.exists() and read(path) != manifest:
        raise ValueError('Continuation protocol changed; choose another directory')
    save(path, manifest)
    save(output/'initial_state.json', state)
    for relative, digest in files.items():
        target = output/'implementation_snapshot'/relative
        if target.exists() and sha(target) != digest:
            raise ValueError('Continuation snapshot changed: '+relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/relative, target)
    # Only exact successful upstream caches; the changed Judge request gets a new key.
    for path in (source/'train/cache').rglob('*.json'):
        relative = path.relative_to(source/'train/cache')
        if path.name.startswith('failed-') or 'judge' in relative.parts:
            continue
        target = output/'train/cache'/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and sha(target) != sha(path):
            raise ValueError('Imported request cache changed')
        shutil.copy2(path, target)
    return manifest, state


def run(output, source):
    import msvcrt
    output = output.resolve()
    manifest, initial = prepare(output, source)
    with (output/'pilot.lock').open('a+b') as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        observe_requests(output)
        state = {'pid': os.getpid(), 'inherited_indices': manifest['inherited_indices'],
                 'indices': manifest['remaining_indices'], 'started_at': datetime.now().astimezone().isoformat()}
        for attempt in range(1, 4):
            prepare(output, source)
            state.update(status='running', stage='train', attempt=attempt)
            state.pop('error', None); state.pop('error_type', None)
            save(output/'run_state.json', state)
            try:
                driver.train(output/'train', manifest['remaining_indices'],
                             round_observer=RoundAudit(output/'train'), initial_state=initial,
                             max_joint_repairs=manifest['max_joint_repairs_per_question'],
                             evidence_config=manifest['candidate_evidence'] if manifest['candidate_evidence']['enabled'] else None)
                prepare(output, source)
                summary = read(output/'train/summary.json')
                save(output/'pilot_results.json', {'scope': manifest['score_policy'],
                    'inherited_indices': manifest['inherited_indices'], 'segment_results': summary})
                (output/'report_zh.md').write_text(
                    '# 分段恢复训练\n\n历史已完成题号：'+str(manifest['inherited_indices'])+
                    '；仅本版本续跑题号：'+str(manifest['remaining_indices'])+
                    '\n\n历史成绩不计入本段指标。本段EM='+str(summary['em'])+'，F1='+str(summary['f1'])+'。\n', encoding='utf-8')
                state.update(status='completed', stage='report',ended_at=datetime.now().astimezone().isoformat())
                save(output/'run_state.json', state)
                return
            except Exception as exc:
                failure = failure_receipt(output, exc)
                state.update(status='stopped', error_type=type(exc).__name__, error=failure['detail'],
                             failure_receipt='failure_receipt.json')
                recover = retryable(state) and attempt < 3
                if recover:
                    state.update(status='waiting_to_retry', delay_seconds=60*attempt)
                save(output/'run_state.json', state)
                if not recover:
                    raise RuntimeError('Continuation stopped; inspect failure_receipt.json') from None
                time.sleep(60*attempt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--from-output', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    prepare(args.output, args.from_output) if args.prepare_only else run(args.output, args.from_output)
