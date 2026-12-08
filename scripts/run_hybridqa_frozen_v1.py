"""Independent source-local frozen questions, three workers, no shared graph.

Only replay/inference can be parallel: sequential S/F learning stays in the
training driver. Each worker has its own model client, S/F copy and cache.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
from copy import deepcopy
from pathlib import Path
from experiment_data_hybridqa_v1 import EXPERIMENT,PREPARED,load_inputs,role_environment,model_roles,score,read,sha
import run_hybridqa_function_v1 as driver
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.source_units_hybridqa_v1 import build_graph
from fibo_hybridqa.schema_function_agent_v5 import run_agent
from fibo_hybridqa.owl_export_v5 import export_graph


def answer_one(n,q,source,schema,functions,ps,output):
    if q['context_id']!=source['context_id']:raise ValueError('Question/source mismatch')
    schema=deepcopy(schema);functions=deepcopy(functions)
    sd=s.digest(schema);fd=s.digest(functions);folder=output/'questions'/f'{n:03d}'
    # Cache and model environment are never shared across question workers.
    cache=folder/'cache';client=ModelClient(role_environment('main'))
    try:
        try:
            graph,key,units=build_graph(client,ps['build'],source,schema,cache)
            s.save(folder/'source_units.json',units)
            trace=run_agent(client,ps['agent'],q['question'],schema,graph,cache,functions=functions)
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
            graph={'entities':[],'object_facts':[],'data_facts':[],'issues':[str(exc)[:2400]],'quarantined':[],'binding_issues':[]}
            trace={'events':[],'answer':None,'abstained':True,'support':[],'reason':'frozen_validation_failure','error':str(exc)[:2400]}
        if s.digest(schema)!=sd or s.digest(functions)!=fd:raise RuntimeError('Frozen S/F mutation')
        s.save(folder/'graph.json',{'context_id':source['context_id'],'schema_sha256':sd,**graph})
        export_graph(schema,graph,folder/'graph.ttl');s.save(folder/'agent_trace.json',trace)
        return trace
    finally:client.close()


def run(stage,workers=3):
    training=EXPERIMENT/'train';replay=EXPERIMENT/'train_replay'
    summary=read(training/'summary.json')
    if summary['status']!='completed' or not summary['freeze_ready']:raise ValueError('Training or runtime audit incomplete')
    schema=read(training/'schema_final.json');functions=read(training/'functions_final.json')
    protocol={**driver.inference_protocol(),'runner_sha256':sha(Path(__file__))}
    sd=s.digest(schema);fd=s.digest(functions)
    if stage=='infer':
        rs=read(replay/'summary.json');rm=read(replay/'manifest.json')
        if rs['status']!='completed' or rs['completed']!=35:raise ValueError('Replay incomplete')
        if any(rm.get(k)!=v for k,v in protocol.items()):raise ValueError('Implementation changed after replay')
        if rm['schema_sha256']!=sd or rm['functions_sha256']!=fd:raise ValueError('Frozen S/F changed after replay')
    split='train' if stage=='replay' else 'test';output=replay if stage=='replay' else EXPERIMENT/'test'
    sources,questions,gold,metric=load_inputs(split)
    manifest={'schema_sha256':sd,'functions_sha256':fd,'agent_actions':['call_function','finish','abstain'],
        'agent_inputs':['question','schema','function_specs','history'],'test_time_updates':False,'fibo_enabled':False,
        'scope':'final-schema training replay' if split=='train' else 'held-out HybridQA dev15',
        'split':split,'selection_manifest_sha256':sha(PREPARED/'selection_manifest.json'),
        'model_roles':model_roles(),'parallel_workers':workers,'cache_policy':'separate per question',**protocol}
    if (output/'manifest.json').exists() and read(output/'manifest.json')!=manifest:raise ValueError('Frozen protocol changed')
    s.save(output/'manifest.json',manifest);s.save(output/'schema_frozen.json',schema);s.save(output/'functions_frozen.json',functions)
    results=[];todo=[]
    for n,q in enumerate(questions,1):
        path=output/'questions'/f'{n:03d}'/'result.json'
        if path.exists():results.append(read(path))
        else:todo.append((n,q))
    def save_summary():
        ordered=sorted(results,key=lambda r:r['sequence']);count=len(ordered)
        s.save(output/'summary.json',{'status':'completed' if count==len(questions) else 'running',
            'completed':count,'expected':len(questions),'em':sum(r['metrics']['em'] for r in ordered)/count if count else 0,
            'f1':sum(r['metrics']['f1'] for r in ordered)/count if count else 0,'results':ordered,'scope':manifest['scope']})
    save_summary()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending={pool.submit(answer_one,n,q,sources[q['context_id']],schema,functions,driver.prompts(),output):(n,q) for n,q in todo}
        for future in as_completed(pending):
            n,q=pending[future];trace=future.result()
            # Reference answers are available only here, outside model workers.
            result={'sequence':n,'question_id':q['id'],'context_id':q['context_id'],'question':q['question'],
                    'metrics':score(trace,gold[q['id']],metric)}
            s.save(output/'questions'/f'{n:03d}'/'result.json',result);results.append(result);save_summary()
            print(stage.upper()+' '+str(n)+' completed '+str(len(results))+'/'+str(len(questions))+' EM='+str(result['metrics']['em']),flush=True)
    if s.digest(schema)!=sd or s.digest(functions)!=fd:raise RuntimeError('Frozen parent S/F mutated')
    save_summary()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--stage',choices=['replay','infer'],required=True)
    p.add_argument('--workers',type=int,default=3);a=p.parse_args()
    if not 1<=a.workers<=3:p.error('workers must be 1..3')
    run(a.stage,a.workers)
