"""Read-only audit of old label collisions; never merge incompatible domains."""
import argparse
from collections import Counter,defaultdict
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.schema_policy_v3 import normalized,qb_packet
from experiment_data_hybridqa_v1 import ROOT,read,sha


def audit(schema):
    labels=defaultdict(list)
    for group in ('object_properties','data_properties'):
        for p in schema[group]:
            labels[(group,normalized(p['label']))].append({
                'id':p['id'],'label':p['label'],'domain':p['domain'],
                'range':p.get('range',p.get('datatype')),'semantic_role':p.get('semantic_role'),
                'description':p['description']})
    collisions=[]
    for (group,label),props in labels.items():
        if len(props)<2:continue
        domains={p['domain'] for p in props};ranges={p['range'] for p in props}
        roles={p['semantic_role'] for p in props}
        same_signature=len(domains)==len(ranges)==len(roles)==1 and None not in roles
        collisions.append({'kind':group,'normalized_label':label,'properties':props,
            'decision':'retain_distinct_domains' if len(domains)>1 else 'review_semantics',
            'same_declared_semantic_signature':same_signature,
            'automatic_merge_performed':False})
    return {'label_collisions':collisions,
        'focus':[c for c in collisions if c['normalized_label'] in ('winnerscount','runnersupcount')],
        'constraint_kinds':dict(Counter(c['kind'] for c in schema['constraints'])),
        'all_constraints_max_one':bool(schema['constraints']) and all(c['kind']=='max_cardinality' and c['count']==1 for c in schema['constraints'])}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--schema',type=Path,default=ROOT/'outputs/hybridqa_football_35_15_v1/frozen/schema.json')
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/hybridqa_football_tbox_v3/schema_audit.json')
    args=parser.parse_args();digest=sha(args.schema);result=audit(read(args.schema))
    result.update(input_schema=str(args.schema),input_sha256=digest,local_qb=qb_packet())
    assert sha(args.schema)==digest;s.save(args.output,result)
    print('Focus label groups:',len(result['focus']),'All old constraints max1:',result['all_constraints_max_one'])


if __name__=='__main__':main()
