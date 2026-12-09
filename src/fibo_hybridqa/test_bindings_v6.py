"""Rebind test fixtures after a graph rebuild; never rewrite function selectors."""
from copy import deepcopy
from .matching_policy_v6 import canonical_text


def rebind_tests(tests, functions, before, after):
    old = {e['id']: e for e in (before or {}).get('entities', [])}
    new = {e['id']: e for e in after['entities']}
    definitions = {f['id']: f for f in functions}
    result, receipts = deepcopy(tests), []
    for test in result:
        if test.get('arguments') is None:continue
        for p in definitions[test['function_id']]['parameters']:
            if p['kind'] not in ('entity','entity_ids') or p['name'] not in test['arguments']:continue
            values=test['arguments'][p['name']]
            values=values if p['kind']=='entity_ids' else [values]
            rebound=[]
            for value in values:
                if value in new or value not in old:
                    rebound.append(value);continue
                previous=old[value]
                sources={e['source_id'] for e in previous.get('evidence',[])}
                candidates=[e for e in new.values() if e['class_id']==previous['class_id']
                    and canonical_text(e['label'])==canonical_text(previous['label'])
                    and sources.intersection(ev['source_id'] for ev in e.get('evidence',[]))]
                if len(candidates)!=1:
                    raise ValueError('TEST_IDENTITY: Cannot uniquely rebind stale test ID '+value+'; regenerate this test against current G')
                replacement=candidates[0]['id'];rebound.append(replacement)
                receipts.append({'function_id':test['function_id'],'parameter':p['name'],
                    'old_id':value,'new_id':replacement,'basis':'same class, exact normalized label, shared original-source evidence',
                    'changes_function_body':False})
            test['arguments'][p['name']]=rebound if p['kind']=='entity_ids' else rebound[0]
    return result, receipts
