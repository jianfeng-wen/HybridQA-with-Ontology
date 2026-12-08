"""Read-only Agent recheck on the completed training smoke's S/G/F."""
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.paper_function_agent_v1 import run_agent
from experiment_data_hybridqa_v1 import ROOT,read,load_inputs,role_environment,score
from run_hybridqa_function_v5 import prompts,inference_protocol


def main():
    root=ROOT/'outputs/hybridqa_football_oak_catalog_v5/smoke'
    folder=root/'train/questions/010';output=root/'agent_recheck'
    schema=read(folder/'schema_adopted.json');functions=read(folder/'functions_adopted.json');graph=read(folder/'graph_adopted.json')
    before=s.digest([schema,functions,graph]);_,questions,gold,metric=load_inputs();q=questions[9]
    s.save(output/'manifest.json',{'scope':'Training question 10 Agent-only recheck; no S/G/F updates',
        'schema_sha256':s.digest(schema),'functions_sha256':s.digest(functions),'graph_sha256':s.digest(graph),
        'implementation':inference_protocol(),'admission_uses_em_f1':False})
    client=ModelClient(role_environment('main'))
    try:trace=run_agent(client,prompts()['agent'],q['question'],schema,graph,output/'cache',functions=functions)
    finally:client.close()
    s.save(output/'agent_trace.json',trace)
    # Reference answers are accessed only AFTER the Agent returns.
    metrics=score(trace,gold[q['id']],metric)
    assert s.digest([schema,functions,graph])==before
    s.save(output/'evaluation.json',metrics)
    print('Agent recheck EM',metrics['em'],'F1',metrics['f1'],'frozen F',len(functions),flush=True)


if __name__=='__main__':main()
