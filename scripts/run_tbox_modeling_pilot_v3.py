"""Schema-only modeling pilot on training contexts; no answers/Agent/test data."""
import argparse
from collections import Counter
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import schema_policy_v3 as policy
from fibo_hybridqa.hybridqa_data import sampled_source
from fibo_hybridqa.requirements_v3 import analyze,Draft,validate_draft
from fibo_hybridqa.requirements_v2 import coverage_report
from fibo_hybridqa.owl_export_v3_policy import export_schema
from fibo_hybridqa.reasoner_policy_v3 import reason
from fibo_hybridqa.model_client_v4 import ModelClient
from experiment_data_hybridqa_v1 import ROOT,load_inputs,role_environment
from run_hybridqa_function_v3 import prompts,TASK_DESCRIPTION,inference_protocol


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--indices',nargs='+',type=int,default=[9,21])
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/hybridqa_football_tbox_v3/modeling_pilot')
    args=parser.parse_args()
    if len(args.indices)!=len(set(args.indices)) or any(i<1 or i>35 for i in args.indices):parser.error('Use unique training sequence IDs 1-35')
    if (args.output/'summary.json').exists():raise FileExistsError('Pilot already finished; use a fresh output directory')
    sources,questions,_,_=load_inputs('train');ps=prompts();schema=policy.Schema().model_dump();material={};rounds=[]
    s.save(args.output/'manifest.json',{'indices':args.indices,'scope':'Schema-only training pilot; no ABox generation or QA metrics',
        'task_description':TASK_DESCRIPTION,'local_qb':policy.qb_packet(),'implementation':inference_protocol()})
    client=ModelClient(role_environment('main'))
    try:
        for n in args.indices:
            print('MODEL '+str(n),flush=True);q=questions[n-1];source=sources[q['context_id']];sample=sampled_source(source)
            folder=args.output/'questions'/f'{n:03d}';material.update(s.source_material(source))
            r,key=analyze(client,ps['requirements'],TASK_DESCRIPTION,q['question'],source,args.output/'cache')
            s.save(folder/'requirements.json',{'question_id':q['id'],'context_id':source['context_id'],'request_key':key,'requirements':r})
            s.save(folder/'input.json',{'question':q,'sampled_source':sample})
            proposal,key=s.invoke(client,ps['draft'],{'question':q['question'],'sampled_source':sample,'requirements':r,
                'previous_schema':schema,'previous_feedback':None,'qb_vocabulary':policy.qb_packet()},Draft,
                lambda v:validate_draft(v,schema,r,material,sample),args.output/'cache')
            candidate=policy.patch_schema(schema,proposal['schema_patch'],material,sample)
            s.save(folder/'schema_patch.json',proposal);s.save(folder/'schema_candidate.json',candidate)
            s.save(folder/'requirement_coverage.json',coverage_report(r,candidate,proposal['coverage']))
            export_schema(candidate,folder/'schema.owl');logical=reason(folder/'schema.owl');s.save(folder/'logical_validation.json',logical)
            accepted=logical['status']=='passed'
            if accepted:schema=candidate
            record={'sequence':n,'question_id':q['id'],'accepted':accepted,'schema_counts':{k:len(v) for k,v in candidate.items()},
                'constraint_kinds':dict(Counter(c['kind'] for c in candidate['constraints']))}
            rounds.append(record);s.save(folder/'result.json',record);print('DONE '+str(n)+' '+logical['status'],flush=True)
        s.save(args.output/'schema.json',schema);export_schema(schema,args.output/'schema.owl')
        s.save(args.output/'summary.json',{'status':'completed','scope':'TBox only; no ABox/QA results',
            'rounds':rounds,'qb_roles':dict(Counter(p['qb_role'] for g in ('object_properties','data_properties') for p in schema[g] if p['qb_role'])),
            'qb_observation_classes':[c['id'] for c in schema['classes'] if c['qb_class']=='Observation'],
            'constraint_kinds':dict(Counter(c['kind'] for c in schema['constraints']))})
    finally:client.close()


if __name__=='__main__':main()
