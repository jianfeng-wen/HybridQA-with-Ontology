"""Read-only roots for the two QA datasets. Never load runtime code from a dataset."""
import os
from pathlib import Path

import yaml


def dataset_roots():
    config = Path(__file__).resolve().parents[2] / 'configs/default.yaml'
    paths = yaml.safe_load(config.read_text(encoding='utf8'))['paths'] if config.exists() else {}
    hybrid = os.environ.get('HYBRIDQA_ROOT') or paths.get('hybridqa')
    tat = os.environ.get('TATQA_ROOT') or paths.get('tatqa_root')
    if not hybrid or not tat:
        raise ValueError('Configure HYBRIDQA_ROOT and TATQA_ROOT or use configs/default.yaml')
    return Path(hybrid).expanduser(), Path(tat).expanduser()


HYBRIDQA_ROOT, TATQA_ROOT = dataset_roots()
