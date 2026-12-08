"""Read-only audit of a frozen function-only replay; no model calls."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from fibo_hybridqa import sequential_schema_v4 as s


def read(path):return json.loads(path.read_text(encoding='utf-8'))


def audit(folder):
    manifest=read(folder/'manifest.json')
    functions=read(folder/'functions_frozen.json');schema=read(folder/'schema_frozen.json')
    failures=[];results=[];actions=Counter();operators=Counter();slot_requests=set()
    if s.digest(schema)!=manifest['schema_sha256']:failures.append('schema hash mismatch')
    if s.digest(functions)!=manifest['functions_sha256']:failures.append('function hash mismatch')
    function_ids={f['id'] for f in functions}
    for path in sorted(folder.glob('questions/*/agent_trace.json')):
        trace=read(path);n=path.parent.name;observations={}
        for event in trace['events']:
            action=event['action'];actions[action['action']]+=1
            if action['action'] not in {'call_function','finish','abstain'}:failures.append(n+': forbidden action')
            if action['action']=='call_function' and action['function_id'] not in function_ids:
                failures.append(n+': unavailable function')
            observation=event.get('observation',{})
            if 'result_id' in observation:
                observations[observation['result_id']]=observation
                for step in observation['trace']:operators[step['operator']]+=1
                slot_requests.update(observation['parameter_extraction']['request_keys'])
        if trace.get('answer'):
            result=observations.get(trace.get('result_id'),{})
            if trace['answer']['value']!=result.get('value'):failures.append(n+': answer differs from executed result')
            if not trace.get('support'):failures.append(n+': answer lacks source support')
            if trace.get('answer_from_function') not in function_ids:failures.append(n+': answer has no frozen function')
        graph=read(path.parent/'graph.json')
        results.append({'sequence':int(n),'answer_from_function':trace.get('answer_from_function'),
            'metrics':read(path.parent/'result.json')['metrics'],
            'binding_issues':len(graph.get('binding_issues',[])),
            'quarantined':len(graph.get('quarantined',[]))})
    summary=read(folder/'summary.json')
    if len(results)!=summary['completed']:failures.append('replay record count mismatch')
    result={'status':'passed' if not failures else 'failed','failures':failures,
        'questions':len(results),'schema_counts':{k:len(v) for k,v in schema.items()},
        'frozen_functions':len(functions),'agent_actions':dict(actions),
        'internal_operator_steps':dict(operators),'slot_extraction_requests':len(slot_requests),
        'em':summary['em'],'f1':summary['f1'],'scope':summary['scope'],'results':results}
    s.save(folder/'audit.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='results'},ensure_ascii=False,indent=2))
    return not failures


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('folder',type=Path)
    sys.exit(0 if audit(parser.parse_args().folder) else 1)
