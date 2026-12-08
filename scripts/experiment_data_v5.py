"""Prepared sources/questions are separate from gold; model roles have separate envs."""
import importlib
import json
from pathlib import Path
import sys
from dotenv import dotenv_values
from run_sequential_schema_v2 import score,sha

ROOT=Path(__file__).resolve().parents[1]
EXPERIMENT=ROOT/'outputs/new_35_15_qwen_judge_v5'
PREPARED=EXPERIMENT/'prepared'


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def lines(path):return [json.loads(s) for s in Path(path).read_text(encoding='utf-8').splitlines() if s.strip()]
def load_inputs(split='train'):
    folder=PREPARED/split;manifest=read(PREPARED/'selection_manifest.json')['splits'][split]
    for name,expected in manifest['file_hashes'].items():
        if sha(folder/name)!=expected:raise ValueError('Prepared dataset changed: '+name)
    sources={s['context_id']:s for s in lines(folder/'sources.jsonl')}
    questions=lines(folder/'questions.jsonl');gold={r['id']:r['reference'] for r in lines(folder/'gold.jsonl')}
    if len(questions)!=manifest['questions'] or set(gold)!={q['id'] for q in questions}:raise ValueError('Prepared question/gold mismatch')
    sys.path.insert(0,'D:/研究生/知识图谱/数据集/TAT-QA')
    metric=importlib.import_module('tatqa_metric')
    return sources,questions,gold,metric


def role_environment(role):
    path=ROOT/('.env.judge' if role=='judge' else '.env')
    env=dict(dotenv_values(path));env['LLM_MAX_TOKENS']='6000' if role=='judge' else '16000'
    if not env.get('OPENAI_API_KEY'):raise ValueError('Missing '+role+' model credentials')
    return env


def model_roles():
    return {role:{'model':role_environment(role)['OPENAI_MODEL'],
                   'base_url':role_environment(role).get('OPENAI_BASE_URL'),
                   'max_output_tokens':role_environment(role)['LLM_MAX_TOKENS'],
                   'thinking':role_environment(role).get('LLM_THINKING','provider_default')}
            for role in ('main','judge')}
