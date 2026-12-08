"""Run the unchanged experiment while recording transport exception causes."""
from datetime import datetime
import json
from pathlib import Path
import runpy
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def install(destination):
    from fibo_hybridqa.model_client_v4 import ModelClient
    original = ModelClient.complete

    def complete(self, system, value):
        started = time.monotonic()
        try:
            return original(self, system, value)
        except Exception as exc:
            chain = []
            seen = set()
            current = exc
            while current is not None and id(current) not in seen:
                seen.add(id(current))
                # No exception messages, URLs, headers, payloads or credentials.
                chain.append({'type': type(current).__module__ + '.' + type(current).__name__,
                              'errno': getattr(current, 'errno', None),
                              'winerror': getattr(current, 'winerror', None),
                              'tls_reason': getattr(current, 'reason', None)
                              if isinstance(getattr(current, 'reason', None), str) else None})
                current = current.__cause__ or current.__context__
            row = {'time': datetime.now().astimezone().isoformat(),
                   'elapsed_seconds': round(time.monotonic() - started, 3),
                   'model': self.env.get('OPENAI_MODEL'), 'protocol': self.protocol,
                   'exception_chain': chain}
            try:
                with Path(destination).open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + '\n')
            except OSError:
                pass  # Diagnostics must never replace the original exception.
            raise

    ModelClient.complete = complete


if __name__ == '__main__':
    output = Path(sys.argv[sys.argv.index('--output') + 1])
    install(output / 'transport_diagnostics.jsonl')
    runpy.run_path(str(ROOT / 'scripts/run_week2_five_groups_v1.py'), run_name='__main__')
