"""Offline fixed-S/F/parameter probes for historical reconstruction regressions."""
from copy import deepcopy
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.oak_runtime_v6 import run_function
from experiment_data_hybridqa_v1 import ROOT,read,sha

BASE=ROOT/'outputs/hybridqa_football_35_15_v6'
OUT=ROOT/'outputs/rebuild_loss_analysis_11_v1'


def online_trace(folder):
    if (folder/'adopted_reanswer.json').exists():return read(folder/'adopted_reanswer.json')
    if (folder/'repair_gate.json').exists() and read(folder/'repair_gate.json')['function_status']=='adopted':return read(folder/'candidate/agent_trace.json')
    return read(folder/'initial/agent_trace.json')


def execute(fn,args,schema,graph):
    before=s.digest(graph)
    try:
        value=run_function(deepcopy(fn),deepcopy(args),deepcopy(schema),graph)
        result={'status':'passed','value':value['value'],'trace':value['trace']}
    except (ValueError,KeyError,TypeError,ArithmeticError,IndexError) as exc:
        result={'status':'failed','error':str(exc),'trace':getattr(exc,'partial_trace',[])}
    if s.digest(graph)!=before:raise RuntimeError('Probe modified graph')
    return result


def brief(value):
    if isinstance(value,dict) and isinstance(value.get('entities'),list):
        return {'entities':len(value['entities']),'examples':value['entities'][:1]}
    if isinstance(value,list):return {'rows':len(value),'examples':value[:1]}
    return value


def run():
    schema=read(BASE/'frozen/schema.json');functions={f['id']:f for f in read(BASE/'frozen/functions.json')}
    lost=read(BASE/'experiment_summary.json')['lost_after_rebuild'];records=[];guards={}
    for n in lost:
        folder=BASE/'train/questions'/f'{n:03d}';replay=BASE/'train_replay/questions'/f'{n:03d}'
        original=read(folder/'graph_adopted.json');rebuilt=read(replay/'graph.json');trace=online_trace(folder)
        old_fn={f['id']:f for f in read(folder/'functions_adopted.json')};probes=[]
        for p in [folder/'graph_adopted.json',replay/'graph.json',folder/'result.json',replay/'result.json']:guards[str(p)]=sha(p)
        for event in trace['events']:
            obs=event.get('observation',{});fid=event['action'].get('function_id')
            if 'result_id' not in obs:continue
            args=obs['parameter_extraction']['arguments'];fn=functions[fid]
            if any(p['kind'] in ('entity','entity_ids','fact','fact_ids') for p in fn['parameters']):raise ValueError('Cannot reuse graph-specific identifiers')
            probe={'function_id':fid,'same_as_online_function':fn==old_fn[fid],'parameters':args,
                'training_graph':execute(fn,args,schema,original),'rebuilt_graph':execute(fn,args,schema,rebuilt)}
            probes.append(probe)
        result=read(replay/'result.json');agent=read(replay/'agent_trace.json')
        record={'sequence':n,'question':result['question'],'online_answer':read(folder/'result.json')['final']['answer'],
            'historical_replay_metrics':result['metrics'],'historical_agent_reason':agent.get('reason'),
            'fixed_function_probes':probes,'original_graph_file':str(folder/'graph_adopted.json'),
            'rebuilt_graph_file':str(replay/'graph.json'),'historical_trace_file':str(replay/'agent_trace.json')}
        records.append(record)
        print('Q',n,flush=True)
        for probe in probes:
            a=probe['training_graph'];b=probe['rebuilt_graph']
            print(probe['function_id'],'sameF',probe['same_as_online_function'],'ARGS',probe['parameters'],flush=True)
            print('ORIGINAL',a['status'],a.get('value'),flush=True);print('REBUILT',b['status'],b.get('value'),b.get('error'),flush=True)
            for side,p in [('old',a),('new',b)]:
                print(side,[(t['step_id'],t['operator'],str(brief(t.get('value')))[:240],t.get('error')) for t in p['trace']],flush=True)
    if any(sha(Path(p))!=h for p,h in guards.items()):raise RuntimeError('Original records modified')
    s.save(OUT/'probes.json',{'model_calls':0,'same_final_schema_and_function':True,'same_semantic_parameters':True,
        'original_answers_and_scores_unchanged':True,'source_hashes':guards,'records':records})


if __name__=='__main__':run()
