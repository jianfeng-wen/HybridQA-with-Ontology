"""Independent per-question frozen S/G/F workers; gold stays in the parent."""
import argparse
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
import run_hybridqa_function_v6 as driver
from experiment_data_hybridqa_v1 import ROOT,PREPARED,load_inputs,read,sha,score,role_environment,model_roles

EXPERIMENT=ROOT/'outputs/hybridqa_football_35_15_v6'


def answer_one(n,q,source,schema,functions,ps,output,probes=None):
    schema=deepcopy(schema);functions=deepcopy(functions);source=deepcopy(source);probes=probes or []
    sd=s.digest(schema);fd=s.digest(functions);folder=output/'questions'/f'{n:03d}';cache=folder/'cache'
    client=ModelClient(role_environment('main'))
    try:
        try:
            graph,key,units=driver.build_graph(client,ps['build'],source,schema,cache)
            s.save(folder/'source_units.json',units)
            agent_functions,registry=driver.current_graph_catalog(client,functions,schema,graph,[],
                folder,history=probes)
            trace=driver.run_agent(client,ps['agent'],q['question'],schema,graph,cache,functions=agent_functions)
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            graph={'entities':[],'object_facts':[],'data_facts':[],'issues':[str(exc)[:3000]],'quarantined':[]}
            trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':'frozen_validation_failure','error':str(exc)[:3000]}
        if sd!=s.digest(schema) or fd!=s.digest(functions):raise RuntimeError('Frozen kernel mutated')
        s.save(folder/'graph.json',{'context_id':source['context_id'],'schema_sha256':sd,**graph})
        driver.export_graph(schema,graph,folder/'graph.ttl');s.save(folder/'agent_trace.json',trace)
        return trace
    finally:client.close()


def run(stage,experiment,workers):
    train=experiment/'train';ready=read(experiment/'freeze_readiness.json')
    if ready['status']!='ready':raise ValueError('Freeze readiness has unresolved runtime defects')
    summary=read(train/'summary.json')
    if summary['status']!='completed' or summary['completed']!=35:raise ValueError('Training is incomplete')
    schema=read(train/'schema_final.json');functions=read(train/'functions_final.json')
    sd=s.digest(schema);fd=s.digest(functions)
    if ready['schema_sha256']!=sd or ready['functions_sha256']!=fd:raise ValueError('Reviewed kernel changed')
    if ready.get('formal_freeze_ready') is not True:
        raise ValueError('Formal freeze gate is not ready; diagnostic evaluation is separate')
    protocol={**driver.inference_protocol(),'runner_sha256':sha(Path(__file__))}
    if stage=='infer':
        replay=read(experiment/'train_replay/summary.json');previous=read(experiment/'train_replay/manifest.json')
        if replay['status']!='completed' or replay['completed']!=35:raise ValueError('Frozen training replay incomplete')
        if any(previous.get(k)!=v for k,v in protocol.items()):raise ValueError('Implementation changed since frozen replay')
        if previous['schema_sha256']!=sd or previous['functions_sha256']!=fd:raise ValueError('S/F changed since replay')
    split='train' if stage=='replay' else 'test';output=experiment/('train_replay' if split=='train' else 'test')
    sources,questions,gold,metric=load_inputs(split)
    probes=read(train/'probes.json')
    manifest={'schema_sha256':sd,'functions_sha256':fd,'test_time_updates':False,'split':split,
        'scope':'final-schema train35 rebuild replay' if split=='train' else 'previously evaluated HybridQA dev15, same-split comparison',
        'model_roles':model_roles(),'selection_manifest_sha256':sha(PREPARED/'selection_manifest.json'),
        'parallel_workers':workers,'worker_policy':'separate client/cache/deepcopied S/F/source, no gold',
        'data_cube_enabled':False,'function_admission':'execution_only',**protocol}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Frozen protocol differs')
    s.save(output/'manifest.json',manifest);s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    results=[];todo=[]
    for n,q in enumerate(questions,1):
        result=output/'questions'/f'{n:03d}'/'result.json'
        if result.exists():results.append(read(result))
        else:todo.append((n,q))
    def checkpoint():
        rows=sorted(results,key=lambda r:r['sequence']);count=len(rows)
        s.save(output/'summary.json',{'status':'completed' if count==len(questions) else 'running',
            'completed':count,'expected':len(questions),
            'em':sum(r['metrics']['em'] for r in rows)/count if count else 0,
            'f1':sum(r['metrics']['f1'] for r in rows)/count if count else 0,'results':rows,'scope':manifest['scope']})
    checkpoint()
    def collect(n,q,trace):
        result={'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
                'metrics':score(trace,gold[q['id']],metric)}
        s.save(output/'questions'/f'{n:03d}'/'result.json',result);results.append(result);checkpoint()
        print(stage.upper(),n,'completed',len(results),'/',len(questions),'EM',result['metrics']['em'],flush=True)
    if workers==1:
        # A transport failure stops before submitting later questions. Resume
        # reuses successful checkpoints instead of creating unscored API work.
        for n,q in todo:collect(n,q,answer_one(n,q,sources[q['context_id']],schema,functions,driver.prompts(),output,probes))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending={pool.submit(answer_one,n,q,sources[q['context_id']],schema,functions,driver.prompts(),output,probes):(n,q) for n,q in todo}
            for future in as_completed(pending):
                n,q=pending[future];collect(n,q,future.result())
    if sd!=s.digest(schema) or fd!=s.digest(functions):raise RuntimeError('Parent kernel mutated')
    checkpoint()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--stage',choices=['replay','infer'],required=True)
    p.add_argument('--experiment',type=Path,default=EXPERIMENT);p.add_argument('--workers',type=int,default=3);a=p.parse_args()
    if not 1<=a.workers<=3:p.error('workers must be 1..3')
    run(a.stage,a.experiment,a.workers)
