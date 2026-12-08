"""Resume the unchanged five-group runner with bounded transport-only retries."""
import argparse
from datetime import datetime
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / 'outputs/hybridqa_week2_exp2_35_15_v2_output64k'
DELAYS = (60, 120, 240, 480, 900)


def retryable(state):
    error = state.get('error', '')
    return state.get('status') == 'stopped' and (
        state.get('error_type') in ('APIConnectionError', 'APITimeoutError', 'ConnectError', 'ReadTimeout', 'ConnectTimeout')
        or (state.get('error_type') == 'RuntimeError'
            and error.startswith('Model transport failed after three attempts: ')))


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def run(output):
    output = output.resolve()
    # Keep the lock open for the supervisor lifetime; Windows releases it on exit.
    with (output / 'supervisor.lock').open('a+b') as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        receipt = {'pid': os.getpid(), 'started_at': datetime.now().astimezone().isoformat(),
                   'retry_delays_seconds': list(DELAYS), 'attempts': [], 'status': 'starting'}
        receipt_path = output / 'supervisor_state.json'
        if receipt_path.exists():
            receipt = read(receipt_path)
            receipt.update(pid=os.getpid(), resumed_at=datetime.now().astimezone().isoformat(), status='starting')
        with (output / 'stdout.log').open('ab', buffering=0) as stdout, (output / 'stderr.log').open('ab', buffering=0) as stderr:
            for attempt in range(len(receipt['attempts']), len(DELAYS) + 1):
                child = subprocess.Popen([sys.executable, '-u', str(ROOT / 'scripts/run_week2_with_transport_diagnostics.py'),
                                          '--output', str(output)], cwd=ROOT, stdout=stdout, stderr=stderr,
                                         env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},
                                         creationflags=subprocess.CREATE_NO_WINDOW)
                receipt.update(status='running', child_pid=child.pid, attempt=attempt + 1)
                receipt['attempts'].append({'attempt': attempt + 1, 'pid': child.pid,
                                            'started_at': datetime.now().astimezone().isoformat()})
                save(receipt_path, receipt)
                code = child.wait()
                state = read(output / 'run_state.json')
                receipt['attempts'][-1].update(exit_code=code, ended_at=datetime.now().astimezone().isoformat())
                if code == 0 and state.get('status') == 'completed':
                    receipt.update(status='completed'); save(receipt_path, receipt); return
                if not retryable(state) or attempt == len(DELAYS):
                    receipt.update(status='stopped', reason='non_transport_error_or_retry_limit')
                    save(receipt_path, receipt); return
                delay = DELAYS[attempt]
                receipt.update(status='waiting_to_retry', delay_seconds=delay)
                save(receipt_path, receipt)
                print(f'Transport failure; resume from checkpoints in {delay}s', flush=True)
                time.sleep(delay)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=DEFAULT)
    run(parser.parse_args().output)
