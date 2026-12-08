"""Read-only source isolation, operator provenance, chain, unit and score audit."""
import argparse
from collections import Counter
import importlib
from pathlib import Path
import sys
from fibo_hybridqa.sequential_schema_v2 import (digest, save, check_graph, source_material,
    operator_manifest, patch_functions)
from run_sequential_schema_v2 import ROOT, load_inputs, read, score, sha


def train(output):
    sources, questions, gold, metric = load_inputs()
    previous_schema = {'classes':[], 'object_properties':[], 'data_properties':[], 'constraints':[]}
    previous_functions = []
    checks = []
    operators = Counter()
    material = {}
    for number, q in enumerate(questions,1):
        folder = output/'questions'/f'{number:03d}'
        result = read(folder/'result.json')
        assert result['question_id']==q['id'] and result['context_id']==q['context_id']
        assert result['previous_schema_sha256']==digest(previous_schema)
        assert result['previous_functions_sha256']==digest(previous_functions)
        source = sources[q['context_id']]
        local = source_material(source); material.update(local)
        for phase in ('initial','repaired'):
            artifact = folder/phase
            if not (artifact/'agent_trace.json').exists(): continue
            graph = read(artifact/'graph.json')
            schema = read(folder/('schema_draft.json' if phase=='initial' else 'schema_repaired.json'))
            clean = {k:graph[k] for k in ('entities','object_facts','data_facts','issues')}
            check_graph(clean,schema,local)
            assert graph['context_id']==q['context_id']
            assert graph['schema_sha256']==digest(schema)
            evaluation = read(artifact/'evaluation.json')
            rescored = score(read(artifact/'agent_trace.json'), gold[q['id']], metric)
            assert all(evaluation[k]==rescored[k] for k in ('em','f1'))
        gate = folder/'repair_gate.json'
        if result['schema_repair_adopted'] or result['function_repair_adopted']:
            assert gate.exists() and read(gate)['accepted'] is True
        assert not result['qa_score_regressed']
        previous_schema = read(folder/'schema_adopted.json')
        previous_functions = read(folder/'functions_adopted.json')
        assert digest(previous_schema)==result['adopted_schema_sha256']
        assert digest(previous_functions)==result['adopted_functions_sha256']
        checks.append({'sequence':number,'context_isolated':True,'schema_function_chain':True,'scores_recomputed':True})
    assert read(output/'schema_final.json')==previous_schema
    assert read(output/'functions_final.json')==previous_functions
    patch_functions([],{'upsert':previous_functions,'rationale':'audit'},previous_schema,material)
    for function in previous_functions:operators.update(step['operator'] for step in function['steps'])
    lock = read(output/'implementation_lock.json')
    assert all(sha(ROOT/name)==expected for name,expected in lock.items())
    assert read(output/'manifest.json')['oak']==operator_manifest()
    audit={'status':'passed','questions':len(checks),'checks':checks,'function_step_operators':dict(operators),
           'actual_local_oak':operator_manifest(),'implementation_lock_unchanged':True,
           'limitation':'Source/type/units and recorded training probes; not independent semantic ontology evaluation.'}
    save(output/'artifact_audit.json',audit)
    return audit


def test(output):
    manifest=read(output/'manifest.json')
    schema,functions=read(output/'schema_frozen.json'),read(output/'functions_frozen.json')
    assert digest(schema)==manifest['schema_sha256'] and digest(functions)==manifest['functions_sha256']
    assert all(sha(ROOT/name)==expected for name,expected in manifest['implementation_lock'].items())
    assert manifest['oak']==operator_manifest()
    for name,expected in manifest['input_hashes'].items():assert sha(ROOT/name)==expected
    for name,expected in manifest['prompt_hashes'].items():assert sha(ROOT/'prompts/sequential_schema_v2'/f'{name}.md')==expected
    import run_frozen_sequential_15_v2 as runner
    sources={s['context_id']:s for s in map(__import__('json').loads,(output/'inputs/sources.jsonl').read_text(encoding='utf-8').splitlines())}
    questions=list(map(__import__('json').loads,(output/'inputs/questions.jsonl').read_text(encoding='utf-8').splitlines()))
    raw={s['table']['uid']:s for s in read(runner.GOLD)}
    refs={}
    for spec in read(ROOT/'configs/six_arm_35_15.json')['inference']:
        for item in spec['questions']:
            record,=[q for q in raw[spec['uid']]['questions'] if q['order']==item['order']]
            refs[item['id']]={'kind':'original_tatqa','record':record}
    sys.path.insert(0,str(runner.GOLD.parents[1])); metric=importlib.import_module('tatqa_metric')
    checks=[]
    for number,q in enumerate(questions,1):
        folder=output/'questions'/f'{number:03d}'
        result=read(folder/'result.json'); graph=read(folder/'graph.json')
        assert graph['context_id']==q['context_id'] and result['question_id']==q['id']
        check_graph({k:graph[k] for k in ('entities','object_facts','data_facts','issues')},schema,source_material(sources[q['context_id']]))
        trace=read(folder/'agent_trace.json'); actual=score(trace,refs[q['id']],metric)
        assert all(result['metrics'][k]==actual[k] for k in ('em','f1'))
        assert result['schema_sha256']==manifest['schema_sha256'] and result['functions_sha256']==manifest['functions_sha256']
        checks.append({'sequence':number,'context_isolated':True,'frozen_hashes':True,'scores_recomputed':True})
    audit={'status':'passed','questions':len(checks),'checks':checks,'no_test_time_kernel_updates':True,
           'implementation_lock_unchanged':True,'actual_local_oak':operator_manifest()}
    save(output/'artifact_audit.json',audit)
    return audit


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['train','test']);args=parser.parse_args()
    result=train(ROOT/'outputs/sequential_schema_35_oak_v3') if args.stage=='train' else test(ROOT/'outputs/frozen_sequential_15_v3_full')
    print({'status':result['status'],'questions':result['questions']})
