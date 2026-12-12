"""Paired inference on identical archived holdout graphs."""
import argparse
import time
from pathlib import Path
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, score, role_environment
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v6 import run_agent


def run(source, output, indices):
    schema = read(source/'schema_frozen.json')
    functions = read(source/'functions_frozen.json')
    _, questions, gold, metric = load_inputs('test')
    manifest = read(source/'manifest.json')
    assert manifest['split']=='test' and s.digest(schema)==manifest['schema_sha256']
    assert s.digest(functions)==manifest['functions_sha256']
    prompt = (ROOT/'prompts/function_pipeline_hybridqa_v6/agent.md').read_text(encoding='utf-8')
    output.mkdir(parents=True,exist_ok=False)
    s.save(output/'plan.json',dict(source=str(source),indices=indices,max_turns=8,
        schema=s.digest(schema),functions=s.digest(functions)))
    rows = []
    for n in indices:
        q = questions[n-1]
        graph = read(source/f'questions/{n:03}/graph.json')
        assert graph['context_id']==q['context_id'] and graph['schema_sha256']==s.digest(schema)
        fingerprint = s.digest([schema,functions,graph])
        for mode in ('frozen','operators','hybrid'):
            folder = output/f'{n:03}'/mode
            client = ModelClient(role_environment('main'))
            usage = []
            complete = client.complete
            def tracked(system,value):
                raw, cost, finish = complete(system,value)
                usage.append(cost)
                s.save(folder/'usage.json',usage)
                return raw,cost,finish
            client.complete = tracked
            start = time.monotonic()
            print(n,mode,flush=True)
            try:
                trace = run_agent(client,prompt,q['question'],schema,graph,folder/'cache',
                                  max_turns=8,functions=functions,mode=mode)
            finally:
                client.close()
            if fingerprint!=s.digest([schema,functions,graph]):
                raise RuntimeError('Frozen inputs changed')
            s.save(folder/'trace.json',trace)
            calls = [e for e in trace['events'] if e['action']['action'] in ('run_program','call_function')]
            rows.append(dict(n=n,mode=mode,seconds=round(time.monotonic()-start,2),
                metrics=score(trace,gold[q['id']],metric),requests=len(usage),
                actions=[e['action']['action'] for e in calls],
                successful=sum('result_id' in e['observation'] for e in calls),
                abstained=trace['abstained'],input_hash=fingerprint))
            s.save(output/'results.json',rows)
            print(rows[-1],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('indices',type=int,nargs='+')
    args=parser.parse_args()
    run(args.source,args.output,args.indices)
