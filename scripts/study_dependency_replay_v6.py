"""Compare selective invalidation against fresh full replay for every training prefix."""
import argparse
from collections import Counter
from copy import deepcopy
from itertools import islice, product
from pathlib import Path

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read, sha
from fibo_hybridqa.dependency_replay_v6 import Replay, delta, execute, explicit_graph, terms
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.domain_kernel_v6 import schema_breaks
from fibo_hybridqa.domain_probes_v6 import fixtures
from fibo_hybridqa.sequential_schema_v4 import digest, save


def check(replay, control):
    actual, expected = replay.fingerprints(), control.fingerprints()
    for name,a,b in zip(('graph','call'),actual,expected):
        missed = [str(k) for k in a.keys() | b.keys() if a.get(k)!=b.get(k)]
        if missed:
            raise ValueError(f'{name} divergence at {missed[:8]}')


def interventions(schema, library, base, call):
    """Synthetic changes on copies of the archived match. The operator and arguments stay real."""
    fid = call['function_id']
    fn = next(f for f in library if f['id']==fid)
    predicate = 'matchHomeTeam'
    home, = [f for f in base['object_facts'] if f['predicate']==predicate]
    omitted = deepcopy(base)
    omitted['object_facts'].remove(home)
    removed = deepcopy(schema)
    next(p for p in removed['object_properties'] if p['id']==predicate)['superproperties'].remove(
        'matchParticipantTeam')
    revised = deepcopy(fn)
    condition, = [c for step in revised['steps'] if step['operator']=='filter_relation_connected'
                   for c in step['arguments']['conditions'] if c['relation_types']==['matchParticipantTeam']]
    condition['exclude'] = True
    modified = [revised if f['id']==fid else f for f in library]
    alternative = deepcopy(schema)
    prop = next(p for p in alternative['object_properties'] if p['id']==predicate)
    alternative['object_properties'].append(dict(prop,id='syntheticSecondRole'))
    both = deepcopy(base)
    both['object_facts'].append(dict(home,id='second_source',predicate='syntheticSecondRole'))
    second = deepcopy(both)
    second['object_facts'].remove(home)
    changed_quote = deepcopy(base)
    original = next(f for f in changed_quote['object_facts'] if f['id']==home['id'])
    original['evidence'] = []
    report = {}
    def trial(name, start, end):
        replay = Replay()
        def step(engine, state, full=False):
            sc,lib,graph = state
            changes = engine.advance(sc,lib,{'match':(graph,[call])},full=full)
            return engine.receipts['match',0]['result'],changes
        before,_ = step(replay,start)
        old_graph = replay.graphs['match']['graph']
        after,changes = step(replay,end)
        oracle = Replay()
        step(oracle,end,True)
        check(replay,oracle)
        item = dict(effect=delta(before,after),before=before['status'],after=after['status'],
                    executed=len(changes['events']),reasons=[e['reasons'] for e in changes['events']],
                    same_value=before.get('value')==after.get('value'),
                    same_support_ids=before.get('support_ids')==after.get('support_ids'),
                    same_dependency_evidence=before.get('evidence')==after.get('evidence'))
        if name=='retract_rule':
            stale = execute(end[0],fn,enrich(end[0],old_graph),call['arguments'])
            item['append_only_status'] = stale['status']
            item['append_only_keeps_old_value'] = stale.get('value')==before.get('value')
            inferred, = [r['fact_id'] for r in old_graph['axiom_derivations']
                         if r['source_fact_id']==home['id']]
            item['edge_in_returned_support'] = inferred in before['support_ids']
        report[name] = item

    initial = (schema,library,base)
    trial('no_change',initial,initial)
    trial('retract_rule',initial,(removed,library,base))
    trial('remove_fact',initial,(schema,library,omitted))
    trial('insert_into_empty',(schema,library,omitted),initial)
    trial('withdraw_evidence',initial,(schema,library,changed_quote))
    trial('alternate_derivation',(alternative,library,both),(alternative,library,second))
    trial('edit_function',initial,(schema,modified,base))
    trial('drop_function',initial,(schema,[f for f in library if f['id']!=fid],base))
    return report


def fill_gap(fid, previous, library, old_graphs, schema, functions, new_graphs, limit=12):
    """Choose a supported input on the previous version only, then freeze it for the new version."""
    fn = next(f for f in library if f['id']==fid)
    updated = next((f for f in functions if f['id']==fid),None)
    def priority(key):
        graph = old_graphs[key]['graph']
        predicates = {f['predicate'] for k in ('object_facts','data_facts') for f in graph[k]}
        return -len(set(fn['schema_dependencies']) & predicates),key
    attempts = 0
    for key in sorted(old_graphs,key=priority):
        graph = old_graphs[key]['graph']
        slots = [fixtures(dict(fn,parameters=[p]),previous,graph,limit=limit) for p in fn['parameters']]
        for choice in islice(product(*slots),limit-attempts):
            args = {k:v for slot in choice for k,v in slot.items()}
            attempts += 1
            before = execute(previous,fn,graph,args)
            if before['status']!='ok' or not before['support_ids']:
                continue
            after = execute(schema,updated,new_graphs[key]['graph'],args)
            return dict(context=key, attempts=attempts, arguments_sha256=digest(args),
                        before=before['status'], after=after['status'], effect=delta(before,after))
        if attempts>=limit:
            break
    return dict(attempts=attempts, before='no_witness')


def deletion_sweep(n,schema,functions,base,calls):
    """Remove one asserted relation family at a time. Keep entities and all other facts fixed."""
    lib = {f['id']:f for f in functions}
    unique = list({digest(c):c for c in calls}.values())
    if not unique:
        return []
    baseline = Replay()
    baseline.advance(schema,functions,{n:(base,unique)})
    rules = baseline.graphs[n]['graph']['axiom_derivations']
    trials = []
    for pos,call in enumerate(unique):
        fn = lib[call['function_id']]
        watched = set(fn['schema_dependencies']) | set(terms(fn['steps']))
        # Walk the materialised proof backwards, including an indirect subproperty or inverse.
        for rule in reversed(rules):
            if rule['predicate'] in watched:
                watched.update(rule['schema_ids'])
        original = baseline.receipts[n,pos]['result']
        for predicate in sorted({f['predicate'] for f in base['object_facts']} & watched):
            removed = {f['id'] for f in base['object_facts'] if f['predicate']==predicate}
            changed = dict(base,object_facts=[f for f in base['object_facts'] if f['id'] not in removed])
            # advance replaces its dictionaries, leaving the start state available for the next trial.
            selective = Replay()
            selective.graphs,selective.receipts = baseline.graphs,baseline.receipts
            selective.functions = baseline.functions
            contexts = {n:(changed,unique)}
            update = selective.advance(schema,functions,contexts)
            oracle = Replay()
            oracle.advance(schema,functions,contexts,full=True)
            check(selective,oracle)
            result = selective.receipts[n,pos]['result']
            trials.append(dict(context=n,function=fn['id'],arguments_sha256=digest(call['arguments']),
                               predicate=predicate,removed=len(removed),before=original['status'],
                               after=result['status'],effect=delta(original,result),
                               value_changed=original.get('value')!=result.get('value'),
                               direct_hit=bool(removed.intersection(original.get('support_ids',[]))),
                               reran=any(e['position']==pos for e in update['events'])))
    return trials


def run(train,output):
    manifest,sources = training_sources(train)
    indices = manifest['indices']
    if not indices or indices!=sorted(set(indices)) or output.resolve().is_relative_to(train.resolve()):
        raise ValueError('Use ordered training snapshots and a separate new output')
    output.mkdir(parents=True,exist_ok=False)
    counts, statuses, effects = Counter(),Counter(),Counter()
    replay,control = Replay(),Replay()
    previous,library = None,None
    contexts, seen = {},set()
    trials, gaps, sweep = {},[],[]
    for n in indices:
        folder = train/'questions'/f'{n:03d}'
        schema = read(folder/'schema_adopted.json')
        functions = read(folder/'functions_adopted.json')
        graph = read(folder/'graph_adopted.json')
        probes = read(folder/'new_probes.json')
        receipt = read(folder/'result.json')
        cid = graph['context_id']
        if (cid not in sources or cid in seen or receipt['sequence']!=n or receipt['context_id']!=cid
                or graph['schema_sha256']!=digest(schema) or (previous is not None and (
                    receipt['previous_schema_sha256']!=digest(previous)
                    or receipt['previous_functions_sha256']!=digest(library)))):
            raise ValueError(f'Broken archive at {n}')
        for field,value in [('adopted_schema',schema),('adopted_functions',functions),('new_probes',probes)]:
            key = field+'_sha256'
            if key in receipt and receipt[key]!=digest(value):
                raise ValueError(f'Changed {field} at {n}')
        seen.add(cid)
        base = explicit_graph(graph)
        definitions = {f['id']:digest(f) for f in functions}
        calls = []
        for p in probes:
            if (p['question_id']!=receipt['question_id'] or p['source']['context_id']!=cid
                    or p['definition_sha256']!=definitions[p['function_id']] or explicit_graph(p['graph'])!=base):
                raise ValueError(f'Probe and adopted state differ at {n}')
            calls.append({k:p[k] for k in ('function_id','arguments')})
        contexts[n] = (base,calls)
        sweep.extend(deletion_sweep(n,schema,functions,base,calls))
        for call in calls:
            if call['function_id']=='get_playoff_team_in_first_international_match':
                trials[n] = interventions(schema,functions,base,call)
                break
        old_graphs = replay.graphs
        change = replay.advance(schema,functions,contexts)
        full = control.advance(schema,functions,contexts,full=True)
        check(replay,control)
        for item in change['affected']:
            if item['change']!='new' and not item['exercised']:
                extra = fill_gap(item['function'],previous,library,old_graphs,schema,functions,replay.graphs)
                gaps.append(dict(sequence=n,function=item['function'],**extra))
        historical = [e for e in change['events'] if e['context']!=n]
        def distinct(events):
            return len({(e['context'],digest(contexts[e['context']][1][e['position']]))
                        for e in events if e['context']!=n})
        counts.update(unique_full=distinct(full['events']),unique_selected=distinct(historical),
                      unique_new=len({digest(c) for c in calls}),
                      affected=sum(f['change']!='new' for f in change['affected']),
                      unexercised=sum(f['change']!='new' and not f['exercised'] for f in change['affected']))
        counts.update(rounds=1, introduced=len(calls), full_graphs=len(full['builds'])-1,
                      full_calls=len(full['events'])-len(calls), selective_graphs=len(change['builds'])-1,
                      selective_calls=len(historical), graph_changes=sum(
                          e['changed'] for e in change['builds'] if e['context']!=n))
        effects.update(e['effect'] for e in historical)
        statuses.update(r['result']['status'] for (key,_),r in control.receipts.items() if key!=n)
        report = dict(sequence=n, schema_sha256=digest(schema), functions_sha256=digest(functions),
                      schema_breaks=schema_breaks(previous or {},schema),
                      full_historical_calls=len(full['events'])-len(calls), equivalent=True, **change)
        save(output/f'{n:03d}.json',report)
        previous,library = schema,functions
        print(n,counts['selective_calls'],counts['full_calls'],flush=True)
    save(output/'interventions.json',trials)
    save(output/'deletions.json',sweep)
    deletions = dict(trials=len(sweep), rerun=sum(e['reran'] for e in sweep),
                     covered_calls=len({(e['context'],e['function'],e['arguments_sha256']) for e in sweep}),
                     effects=Counter(e['effect'] for e in sweep),
                     values_changed=sum(e['value_changed'] for e in sweep),
                     direct_hits=sum(e['direct_hit'] for e in sweep),
                     missed_changes=sum(e['value_changed'] and not e['direct_hit'] for e in sweep))
    summary = dict(manifest_sha256=sha(train/'manifest.json'), counts=counts, historical_status=statuses,
                   effects=effects, supplementary=gaps, deletions=deletions,equivalent=True, distinct_functions=len({
                       call['function_id'] for _,calls in contexts.values() for call in calls}))
    save(output/'summary.json',summary)
    print(summary)
    return summary


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
