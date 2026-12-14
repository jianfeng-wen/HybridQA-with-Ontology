"""Training-only, read-only probes of cross-view joins and chronological name retrieval."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read, sha
from replay_schema_impact_v6 import aligned_links, captain_function, captain_view, pair_columns
from fibo_hybridqa.graph_identity_v6 import exact_reference
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.local_alignment_v6 import align, unique_choice
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.schema_impact_v6 import ImpactObserver
from fibo_hybridqa.sequential_schema_v4 import digest, save


GROUPS = {
    'team': {'team', 'club', 'team name'},
    'person': {'player', 'best scorers', 'captain', 'coach', 'head coach', 'manager'},
    'ground': {'ground', 'stadium', 'home venue', 'venue'},
}


def mentions(source):
    cells = source['table']['cells']
    headers = {c['column']:exact_reference(c['raw_text']) for c in cells if c['row']==0}
    linked = defaultdict(set)
    for p in source['paragraphs']:
        if p['kind']=='linked_passage' and p['text'].strip():
            for cid in p['linked_cells']:
                linked[cid,p['wiki_id']].add(digest(p['text']))
    for c in cells:
        if not c['row'] or len(c['links'])!=1:
            continue
        bodies = linked[c['id'],c['links'][0]]
        if len(bodies)!=1:
            continue
        name = exact_reference(c['raw_text'])
        for group, vocab in GROUPS.items():
            if name and headers.get(c['column']) in vocab:
                yield group, name, c['links'][0], c['id'], next(iter(bodies))


def chronological(sources):
    """Rank prior surfaces only. Current wiki IDs are withheld from candidate selection."""
    catalog = defaultdict(lambda: defaultdict(set))
    passages = defaultdict(lambda: defaultdict(set))
    counts, errors = Counter(), []
    methods = {'exact':(100,0), 'fuzzy80':(80,0), 'margin10':(80,10)}
    results = {k:Counter() for k in [*methods,'same_text']}
    for source in sources:
        rows = list(mentions(source))
        for group, name, wiki, cid, body in rows:
            prior = catalog[group]
            seen = any(wiki in ids for ids in prior.values())
            counts['seen' if seen else 'unseen'] += 1
            names = {surface:surface for surface in prior}
            for method in results:
                if method=='same_text':
                    best = None
                    candidates = passages[group].get(body,set())
                else:
                    best = unique_choice(name, names, *methods[method])
                    candidates = prior.get(best,set())
                if len(candidates)!=1:
                    results[method]['missed' if seen else 'rejected_unseen'] += 1
                elif wiki in candidates:
                    results[method]['correct'] += 1
                else:
                    results[method]['wrong_seen' if seen else 'wrong_unseen'] += 1
                    errors.append(dict(method=method, cell=cid, query=name, selected=best,
                                       matched_page=next(iter(candidates)), current_page=wiki,
                                       same_text=bool(candidates & passages[group].get(body,set()))))
        for group, name, wiki, _, body in rows:
            catalog[group][name].add(wiki)
            passages[group][body].add(wiki)
    return dict(counts=counts, results=results, errors=errors)


def coach_rows(source, graph):
    """Use the other column to locate a tenure. Do not consult the Club's evidence or name."""
    cells = source['table']['cells']
    col, = [c['column'] for c in cells if not c['row']
            and exact_reference(c['raw_text']) in ('coach','head coach')]
    rows = {}
    for c in cells:
        if c['row'] and c['column']==col:
            tenure, = {f['subject'] for f in graph['object_facts'] if f['predicate']=='tenureCoach'
                       and any(r['source_id']==c['id'] and r['quote']==c['raw_text'] for r in f['evidence'])}
            club, = {f['object'] for f in graph['object_facts']
                     if f['predicate']=='tenureClub' and f['subject']==tenure}
            rows[c['row']] = club
    return rows


def probe(source, graph, view, schema, fn, method):
    mapping = align(source,graph,view,'Club','Team','Team',method=method,role='tenureClub')
    labels = {e['id']:e['label'] for e in view['entities'] if e['class_id']=='Team'}
    clubs = coach_rows(source,graph)
    ready = enrich(schema,view)
    counts = Counter()
    checks = []
    for team, person in pair_columns(source):
        club = clubs[team['row']]
        pair = mapping.get(club)
        counts['positive' if person['raw_text'].strip() else 'blank'] += 1
        if not pair:
            counts['abstain'] += 1
            continue
        label = labels[pair['target']]
        counts['mapped'] += 1
        result = run_function(fn,{'team_label':label},schema,ready,prepared=True)
        supported = sorted(aligned_links(ready,team,person).intersection(result['fact_ids']))
        if label != team['raw_text']:
            status = 'wrong_team'
        elif person['raw_text'].strip():
            status = 'supported' if result['value']==[person['raw_text']] and supported else 'failed'
        else:
            status = 'empty' if result['value']==[] else 'spurious'
        counts[status] += 1
        checks.append(dict(row=team['row'],club=club,pair=pair,status=status,cited=supported))
    return dict(counts=counts, checks=checks, extra_clubs=len(mapping.keys()-set(clubs.values())))


def controls(source, graph, schema, fn):
    """Swap evidence packages between two clubs, keeping the tenure facts fixed."""
    clubs = list(coach_rows(source,graph).values())
    changed = deepcopy(graph)
    nodes = {e['id']:e for e in changed['entities']}
    a,b = (nodes[k] for k in clubs[:2])
    if a==b:
        raise ValueError('Need two distinct clubs')
    for key in ('label','evidence'):
        a[key],b[key] = b[key],a[key]
    return {m:probe(source,changed,graph,schema,fn,m) for m in ('page','checked')}


def replay(train, output, indices, sources):
    observer = ImpactObserver(output/'impact_observations', archived=True)
    ordered, reports = {}, {}
    for n in indices:
        folder = train/'questions'/f'{n:03d}'
        source = sources[read(folder/'result.json')['context_id']]
        observer.observe(folder,n,source)
        if observer.failed_at is not None:
            raise ValueError(f'Incomplete replay at {n}')
        ordered[n] = source
        reports[n] = read(observer.destination/f'{n:03d}.json')
    if len({s['context_id'] for s in ordered.values()})!=len(ordered):
        raise ValueError('Repeated training context')
    return ordered, reports


def run(train, output):
    manifest, sources = training_sources(train)
    indices = manifest['indices']
    if output.resolve().is_relative_to(train.resolve()) or not indices or indices!=sorted(set(indices)):
        raise ValueError('Require ordered training rounds and a new output outside the archive')
    output.mkdir(parents=True,exist_ok=False)
    ordered, reports = replay(train,output,indices,sources)
    # Second pass re-derives all saved observations, checking equality without rewriting.
    replay(train,output,indices,sources)
    stats = Counter()
    trials, swaps = {}, {}
    fn = None
    for n, report in reports.items():
        routing = report['routing']
        stats.update(rounds=1, prior=routing['possible_prior_contexts'],
                     touched=len(routing['header_candidates']), issues=len(report['issues']),
                     plans=len(routing['selected']), review=len(routing['migration_review']))
        folder = train/'questions'/f'{n:03d}'
        schema = read(folder/'schema_adopted.json')
        if fn:
            headers = {exact_reference(c['raw_text']) for c in ordered[n]['table']['cells'] if not c['row']}
            if {'team','captain','coach'}<=headers:
                graph = read(folder/'graph_adopted.json')
                trials[n] = (ordered[n],graph,graph,schema,fn)
                swaps[n] = controls(ordered[n],graph,schema,fn)
        for match in routing['selected']:
            plan = match['plan']
            if plan['association']!='Team' or 'teamCaptain' not in {p['predicate'] for p in plan['fields']}:
                continue
            library = {f['id']:f for f in read(folder/'functions_adopted.json')}
            fn = captain_function(library['get_shirt_sponsor_by_team'],schema)
            origin = match['origin']
            issues = [i for i in reports[origin]['issues'] if i['id'] in match['issue_ids']]
            view = captain_view(ordered[origin],schema,plan,issues)
            view['context_id'] = ordered[origin]['context_id']
            graph = read(train/'questions'/f'{origin:03d}'/'graph_adopted.json')
            trials[origin] = (ordered[origin],graph,view,schema,fn)
    if not swaps or len(trials)<2:
        raise ValueError('Study requires both a captain repair and a later coach table')
    results = {}
    for n, args in trials.items():
        results[n] = {m:probe(*args,m) for m in ('label','fuzzy','cell','page','checked')}
    summary = dict(manifest_sha256=sha(train/'manifest.json'), observations=digest(list(reports.values())),
                   repeat_verified=True, stats=stats, names=chronological(ordered.values()),
                   tools={n:digest(args[-1]) for n,args in trials.items()}, joins=results, swaps=swaps)
    save(output/'summary.json',summary)
    print(stats, summary['names']['counts'],summary['names']['results'])
    for group in (results,swaps):
        for n, methods in group.items():
            print(n, {k:dict(v['counts']) for k,v in methods.items()})


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
