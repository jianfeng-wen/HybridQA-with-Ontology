"""Explicit runtime output policies that are shared across operators."""
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[2]
UNIT_UNKNOWN_CONFIG=ROOT/'configs/unit_unknown_policy_v1.json'


def unit_unknown_policy(path=UNIT_UNKNOWN_CONFIG):
    value=json.loads(Path(path).read_text(encoding='utf-8'))
    if value.get('version')!='unit-unknown-policy-v1':raise ValueError('Unsupported unit policy')
    if value.get('severity')!='error' or value.get('block_answer_ready') is not True:
        raise ValueError('UNIT_UNKNOWN must remain a blocking error')
    return value
