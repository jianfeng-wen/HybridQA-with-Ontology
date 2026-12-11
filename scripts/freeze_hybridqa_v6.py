"""Freeze reviewed training artifacts without rewriting historical results."""
import argparse
import shutil
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import schema_policy_v6 as policy
from fibo_hybridqa.freeze_gate_v7 import evaluate as evaluate_freeze_gate
from fibo_hybridqa.reasoner_policy_v3 import reason
from experiment_data_hybridqa_v1 import ROOT,load_inputs,read,sha
import run_hybridqa_function_v6 as driver

EXPERIMENT=ROOT/'outputs/hybridqa_football_35_15_v6'


def run(experiment):
    training=experiment/'train';summary=read(training/'summary.json');review=read(experiment/'runtime_review.json')
    if summary['status']!='completed' or summary['completed']!=35:raise ValueError('Training incomplete')
    if review['status']!='reviewed' or review['unresolved']:raise ValueError('Unresolved runtime claims require investigation')
    for relative,digest in review['guarded_artifacts_sha256'].items():
        if sha(training/relative)!=digest:raise ValueError('Reviewed artifact changed: '+relative)
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    sd=s.digest(schema);fd=s.digest(functions)
    if sd!=review['schema_sha256'] or fd!=review['functions_sha256']:raise ValueError('Reviewed S/F changed')
    sources,_,_,_=load_inputs();material={}
    for source in sources.values():material.update(s.source_material(source))
    policy.check_schema(schema,material)
    s.patch_functions([],{'upsert':functions,'remove_ids':[],'tests':[],'rationale':'Final read-only contract check'},schema,material)
    preflight_logical=reason(training/'schema_final.owl')
    gate=evaluate_freeze_gate(training,logical_validation=preflight_logical)
    s.save(experiment/'freeze_gate_v7.json',gate)
    if not gate['formal_freeze_ready']:
        raise ValueError('Formal freeze gate blocked: '+repr(gate['blocking_checks']))
    receipts={}
    for path in (training/'questions').glob('*/*/function_tests.json'):
        for test in read(path)['tests']:
            if test['status']=='passed' and test.get('definition_sha256'):
                receipts.setdefault((test['function_id'],test['definition_sha256']),[]).append(str(path.relative_to(experiment)))
    missing=[f['id'] for f in functions if (f['id'],s.digest(f)) not in receipts]
    if missing:raise ValueError('Final functions have no matching executed definition receipt: '+repr(missing))
    frozen=experiment/'frozen';frozen.mkdir(exist_ok=True)
    for src,name in [(training/'schema_final.json','schema.json'),(training/'schema_final.owl','schema.owl'),(training/'functions_final.json','functions.json')]:
        dst=frozen/name
        if dst.exists() and sha(src)!=sha(dst):raise ValueError('Existing frozen artifact differs: '+name)
        shutil.copy2(src,dst)
    logical=preflight_logical;s.save(frozen/'logical_validation.json',logical)
    if logical['status']!='passed':raise ValueError('Final OWL not verified')
    manifest={'schema_sha256':sd,'functions_sha256':fd,'function_count':len(functions),
        'execution_receipts':{f['id']:receipts[(f['id'],s.digest(f))] for f in functions},
        'function_admission':'execution_only','runtime_review_sha256':sha(experiment/'runtime_review.json'),
        'data_cube_enabled':False,'implementation':driver.inference_protocol()}
    s.save(frozen/'manifest.json',manifest)
    s.save(experiment/'freeze_readiness.json',{'status':'ready','diagnostic_ready':gate['diagnostic_ready'],
        'formal_freeze_ready':gate['formal_freeze_ready'],'freeze_gate_sha256':s.digest(gate),
        'schema_sha256':sd,'functions_sha256':fd,
        'original_training_summary_freeze_ready':summary['freeze_ready'],'runtime_review':'reviewed',
        'logical_validation':'passed','execution_receipts_verified':True,
        'meaning':'Ready to execute frozen replay/test; does not assert answer correctness or graph completeness'})
    print('Frozen verified S/F:',len(schema['classes']),'classes,',len(functions),'functions',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--experiment',type=Path,default=EXPERIMENT);a=p.parse_args();run(a.experiment)
