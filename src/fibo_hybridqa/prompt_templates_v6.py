"""Reviewable stage prompts and their protocol fingerprints."""
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]/'prompts'/'function_pipeline_hybridqa_v6'
NAMES = ('batch_requirements', 'batch_schema', 'batch_compose', 'batch_repair',
         'function_rules', 'temporal_intent', 'temporal_review', 'segmented_build', 'graph_coverage')


def load_prompt(name):
    if name not in NAMES:
        raise ValueError('Unknown stage prompt: '+name)
    value = (ROOT/(name+'.md')).read_text(encoding='utf-8').strip()
    if not value:
        raise ValueError('Empty stage prompt: '+name)
    return value+'\n'


def manifest():
    return {'stage_template/'+name: sha256((ROOT/(name+'.md')).read_bytes()).hexdigest()
            for name in NAMES}
