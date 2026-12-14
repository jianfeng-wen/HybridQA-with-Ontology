"""Fixed football35/15 data, official HybridQA metrics and separate model roles."""
import json
from pathlib import Path
from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
from dotenv import dotenv_values
from fibo_hybridqa.hybridqa_data import sha,score,official_metric_functions

ROOT=Path(__file__).resolve().parents[1]
EXPERIMENT=ROOT/'outputs/hybridqa_football_35_15_v1'
PREPARED=EXPERIMENT/'prepared'
METRIC=HYBRIDQA_ROOT / 'HybridQA/evaluate_script.py'

def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def lines(path):return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]

def load_inputs(split='train', *, prepared=None):
    root = Path(prepared) if prepared else PREPARED
    manifest = read(root/'selection_manifest.json')
    if prepared and (split != 'test' or manifest.get('version') != 'disjoint-dev-v6-2' or
                     manifest.get('excluded_manifest_sha256') != sha(PREPARED/'selection_manifest.json')):
        raise ValueError('Transfer cohort must exclude the active training and development data')
    spec = manifest['splits'][split]
    folder = root/split
    for name,expected in spec['file_hashes'].items():
        if sha(folder/name)!=expected:raise ValueError('Prepared data changed: '+name)
    if sha(METRIC)!=manifest['raw_inputs_sha256'][str(METRIC.resolve())]:raise ValueError('Official metric changed')
    sources={s['context_id']:s for s in lines(folder/'sources.jsonl')};questions=lines(folder/'questions.jsonl')
    gold={g['id']:g['reference'] for g in lines(folder/'gold.jsonl')}
    if len(questions)!=spec['questions'] or set(gold)!={q['id'] for q in questions}:raise ValueError('Questions/gold mismatch')
    if set(sources)!={q['context_id'] for q in questions}:raise ValueError('Question/context mismatch')
    return sources,questions,gold,official_metric_functions(METRIC)

def role_environment(role):
    import os
    env=dict(dotenv_values(ROOT/('.env.judge' if role=='judge' else '.env')))
    # Explicit escape hatch for a broken local proxy: HYBRIDQA_DISABLE_PROXY=1 makes
    # every role connect directly. model_roles() records the choice as
    # transport_route='default', so such a run stays distinguishable from the
    # historical explicit-proxy runs.
    if os.environ.get('HYBRIDQA_DISABLE_PROXY')=='1':env.pop('LLM_HTTP_PROXY',None)
    env['LLM_MAX_TOKENS']=env.get('LLM_MAX_TOKENS') or ('6000' if role=='judge' else '65536')
    if int(env['LLM_MAX_TOKENS'])<1:raise ValueError('LLM_MAX_TOKENS must be positive')
    if not env.get('OPENAI_API_KEY'):raise ValueError('Missing '+role+' credentials')
    return env

def model_roles():
    result={}
    for role in ('main','judge'):
        env=role_environment(role)
        protocol=env.get('LLM_PROTOCOL','auto')
        if protocol=='auto':
            protocol='anthropic' if '/anthropic' in env.get('OPENAI_BASE_URL','') else 'openai'
        result[role]={'model':env['OPENAI_MODEL'],
            'base_url':env.get('OPENAI_BASE_URL'),
            'protocol':protocol,
            'max_output_tokens':env['LLM_MAX_TOKENS'],
            'temperature':0,
            'streaming':True,
            'response_format':'json_object' if protocol=='openai' else None,
            'request_timeout_seconds':env.get('LLM_REQUEST_TIMEOUT_SECONDS','300'),
            'transport_attempts':env.get('LLM_TRANSPORT_ATTEMPTS','3'),
            'transport_route':'explicit_http_proxy' if env.get('LLM_HTTP_PROXY') else 'default',
            'thinking':env.get('LLM_THINKING','provider_default')}
    return result

def answer_contract():
    return {'benchmark':'HybridQA official normalized text EM / token-overlap F1; NO TAT-QA scale-aware scoring.',
        'numeric':'Executor numeric values use base units and ratios as fractions. Format source-backed spans with declared helpers if a textual reported form is required; never copy a reference into program constants.',
        'text':'Return the source-grounded name/date/place/other requested span. Preserve a reported string attribute when punctuation, units or lexical form matter, alongside a numeric property only when justified.',
        'repair':'Wrong extraction, wrong entity link, formula and required output formatting are real failures.',
        'evidence':'Only facts from the CURRENT table and its linked passages; same wiki URI is an identity clue, not proof that all mentions are identical.',
        'test':'No test reference in build or Agent. S and F are frozen.'}
