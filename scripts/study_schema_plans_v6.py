"""Offline v6 study. Historical G is a diagnostic reference, never the input to plan compilation."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read, sha
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.domain_graph_v6 import validate_shapes
from fibo_hybridqa.football_paths_v6 import row_paths
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.graph_identity_v6 import normalize_graph_ids, canonicalize_fact_ids
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.program_contract_v6 import validate_program
from fibo_hybridqa.schema_plans_v6 import schema_plans, season_span, passage_obligations


def witness_counts(plans, source, graph):
    """Require a cited fact for each nonempty candidate slot on the same subject."""
    supported = defaultdict(set)
    table = source['table']
    cells = {c['id']:c for c in table['cells'] if c['row'] not in table['header_rows']}
    rows = defaultdict(dict)
    for cell in cells.values():
        rows[cell['row']][cell['column']] = cell
    for f in graph['object_facts'] + graph['data_facts']:
        for ref in f['evidence']:
            cid = ref['source_id']
            if cid in cells and ref['quote'].strip() and ref['quote'] in cells[cid]['raw_text']:
                supported[f['predicate'],cid].add(f['subject'])
    results = []
    for plan in plans:
        tested = []
        for row in rows.values():
            fields = {p['predicate']:row[p['column']]['id'] for p in plan['fields']
                      if p['column'] in row and row[p['column']]['raw_text'].strip().lower() not in ('','-','n/a')}
            if len(fields)>=2 and set(plan['keys'])<=fields.keys():
                tested.append(bool(set.intersection(*(supported[pid,cid] for pid,cid in fields.items()))))
        results.append(dict(plan, tested=len(tested), witnessed=sum(tested)))
    return results


def span_program(original, schema):
    """Specialize one existing program for the scorer-record representation, keeping the parent."""
    fn = deepcopy(original)
    fn.update(id='get_scorer_club_by_season_label', label='Scorer club by season label',
              description='Find the club of a listed top scorer by player and exact source season label.')
    param = next(p for p in fn['parameters'] if p['name']=='season_year')
    param.update(name='season_label', kind='string', description='Season label exactly as printed.',
                 slot=dict(type='string', description='Original season label.', enum=None))
    remap = {'PlayerSeasonTeam':'TopScorerRecord','seasonYear':'topScorerSeasonLabel',
             'seasonPlayer':'topScorerPlayer','seasonClub':'topScorerClub'}
    fn['schema_dependencies'] = [remap.get(x,x) for x in fn['schema_dependencies']]
    for step in fn['steps']:
        args = step['arguments']
        if step['operator']=='traverse_relations':
            args['relation_types'] = [remap[x] for x in args['relation_types']]
        elif step['operator']=='filter_numeric':
            step['operator']='filter_categorical'
            args['conditions']=[dict(field='topScorerSeasonLabel', values=[{'$param':'season_label'}], exclude=False)]
    fn['evidence'] = next(p['evidence'] for p in schema['data_properties'] if p['id']=='topScorerSeasonLabel')
    fn = s.FunctionDef.model_validate(fn).model_dump()
    validate_program(fn, schema)
    return fn


def span_trial(source, old, schema, original):
    """Bounded 4 -> 7 replay, explicitly limited to the two matching top-scorer tables."""
    plans = {p['association']:p for p in schema_plans(schema, source)}
    plan = plans['TopScorerRecord']
    if plan['status'] != 'candidate' or source['context_id'] in plan['shared_origins']:
        raise ValueError('Need independent co-occurring header evidence')
    cols = {p['predicate']:p['column'] for p in plan['fields']}
    cells = {(c['row'],c['column']):c for c in source['table']['cells']}
    if source['table']['header_rows'] != [0] or any(cells[0,cols[k]]['raw_text'] != v for k,v in
            [('topScorerPlayer','Best scorers'),('topScorerClub','Team'),
             ('topScorerSeasonLabel','Season'),('topScorerGoals','Goals')]):
        raise ValueError('Unverified top-scorer column mapping')
    graph = {k:deepcopy(old[k]) for k in ('entities','object_facts','data_facts','issues')}
    if old.get('axiom_derivations'):
        raise ValueError('Expected base facts for the historical season fixture')
    before = binding_issues(schema, graph)
    nodes = {e['id']:e for e in graph['entities']}
    if any(e['class_id'] in ('Competition','TopScorerRecord') for e in nodes.values()):
        raise ValueError('Fixture already contains target records')
    title, = [p for p in source['paragraphs'] if p.get('source_uid')=='title']
    if title['text'] != source['table']['title'] or not title['text'].endswith('Premier League'):
        raise ValueError('Unverified competition title')
    title_ref = [dict(source_id=title['id'], quote=title['text'])]
    graph['entities'].append(dict(id='league', class_id='Competition', label=title['text'], evidence=title_ref))
    graph['data_facts'].append(dict(id='leagueName', subject='league', predicate='competitionName',
                                    value=title['text'], unit=None, evidence=title_ref))
    cases = []
    replaced = set()
    def ref(c):
        return [dict(source_id=c['id'], quote=c['raw_text'])]
    for row in sorted({r for r, _ in cells if r}):
        season = cells[row,cols['topScorerSeasonLabel']]
        period = season_span(season['raw_text'])
        if not period:
            continue
        record, = [e for e in nodes.values() if e['class_id']=='PlayerSeasonTeam'
                   and ref(season)[0] in e['evidence']]
        eid = record['id']
        links = [f for f in graph['object_facts'] if f['subject']==eid]
        if (Counter(f['predicate'] for f in links) != Counter(['seasonPlayer','seasonClub']) or
                any(f['subject']==eid for f in graph['data_facts']) or
                any(f['object']==eid for f in graph['object_facts'])):
            raise ValueError('Do not retype a record with additional dependencies')
        replaced.add(eid)
        replaced.update(f['id'] for f in links)
        for f in links:
            f['predicate'] = {'seasonPlayer':'topScorerPlayer','seasonClub':'topScorerClub'}[f['predicate']]
            if ref(cells[row,cols[f['predicate']]])[0] not in f['evidence']:
                raise ValueError('Participant evidence belongs to another row')
        player, = [nodes[f['object']] for f in links if f['predicate']=='topScorerPlayer']
        club, = [f['object'] for f in links if f['predicate']=='topScorerClub']
        expected, = [f['value'] for f in graph['data_facts'] if f['subject']==club and f['predicate']=='clubName']
        cases.append(dict(row=row, period=period, player=player['label'], expected=expected,
                          source_name=cells[row,cols['topScorerPlayer']]['raw_text']))
        record['class_id'] = 'TopScorerRecord'
        graph['object_facts'].append(dict(id='comp'+eid, subject=eid, predicate='topScorerCompetition',
                                          object='league', evidence=title_ref))
        graph['data_facts'].append(dict(id='time'+eid, subject=eid, predicate='topScorerSeasonLabel',
                                         value=period['label'], unit=None, evidence=ref(season)))
        goals = cells[row,cols['topScorerGoals']]
        if goals['raw_text'].isdigit():
            unit = dict(kind='count', unit='goal', multiplier='1', evidence=ref(cells[0,goals['column']]))
            graph['data_facts'].append(dict(id='goals'+eid, subject=eid, predicate='topScorerGoals',
                                             value=goals['raw_text'], unit=unit, evidence=ref(goals)))
    graph, identity = normalize_graph_ids(graph, schema, source['context_id'])
    if identity['quarantined_references'] or identity['schema_boundary_omissions']:
        raise ValueError('Unresolved references')
    canonicalize_fact_ids(graph, source['context_id'])
    check_graph(graph, schema, s.source_material(source))
    for kind in ('entities','object_facts','data_facts'):
        after = {x['id']:x for x in graph[kind]}
        if any(after.get(x['id'])!=x for x in old[kind] if x['id'] not in replaced):
            raise ValueError('Migration changed an unrelated record')
    updated = enrich(schema, graph)
    fn = span_program(original, schema)
    for idx, c in enumerate(cases):
        def execute(player, season):
            res = run_function(fn, dict(player_name=player, season_label=season), schema, updated, prepared=True)
            return res['value'], res['fact_ids']
        label = c['period']['label']
        result, support = execute(c['player'], label)
        c['bound_call'] = result == [c['expected']] and bool(support)
        c['source_name_call'] = execute(c['source_name'],label)[0] == [c['expected']]
        c['reject_single_year'] = execute(c['player'],str(c['period']['start_year']))[0] == []
        c['reject_other_season'] = execute(c['player'], cases[(idx+1)%len(cases)]['period']['label'])[0] == []
        numeric = dict(player_name=c['player'], season_year=c['period']['start_year'])
        c['reject_numeric_parent'] = run_function(original, numeric, schema, updated, prepared=True)['value']==[]
    legacy = dict(player_name=cells[1,cols['topScorerPlayer']]['raw_text'],
                  season_year=int(cells[1,cols['topScorerSeasonLabel']]['raw_text']))
    legacy_calls = [run_function(original, legacy, schema, g)['value'] for g in (old, graph)]
    return {'cases':cases, 'plan':plan, 'replaced_ids':sorted(replaced), 'schema_sha256':s.digest(schema),
            'identity_before':before, 'identity_after':binding_issues(schema, graph),
            'shape_violations':validate_shapes(schema, updated)['violations'], 'legacy_calls':legacy_calls,
            'row_paths':row_paths(schema, source, graph), 'function_candidate':fn, 'graph_candidate':graph}


def run(train, output):
    manifest, sources = training_sources(train)
    if output.resolve().is_relative_to(train.resolve()) or manifest['indices'] != list(range(1,36)):
        raise ValueError('Use a separate output and the fixed 35 training contexts')
    if any(src['table']['header_rows'] != [0] for src in sources.values()):
        raise ValueError('This study requires verified single-row headers')
    output.mkdir(parents=True, exist_ok=False)
    counts = Counter()
    previous = {}
    for n in manifest['indices']:
        folder = train/'questions'/f'{n:03d}'
        schema = read(folder/'schema_adopted.json')
        graph = read(folder/'graph_adopted.json')
        record = read(folder/'result.json')
        if (graph['schema_sha256'] != s.digest(schema) or graph['context_id'] != record['context_id'] or
                (previous and record['previous_schema_sha256'] != s.digest(previous))):
            raise ValueError('Unverified schema or context')
        source = sources[graph['context_id']]
        report = {'context_id':source['context_id'], 'graph_sha256':sha(folder/'graph_adopted.json')}
        for key, sc in [('prior',previous),('current',schema)]:
            plans = schema_plans(sc, source)
            rows = witness_counts(plans, source, graph)
            for mode, items in [('all',rows), ('shared',[x for x in rows if x['status']=='candidate'])]:
                prefix = f'{key}_{mode}_'
                counts[prefix+'contexts'] += bool(items)
                counts[prefix+'plans'] += len(items)
                counts[prefix+'tested'] += sum(r['tested'] for r in items)
                counts[prefix+'witnessed'] += sum(r['witnessed'] for r in items)
            report[key]=rows
        claims = passage_obligations(schema,source,graph)
        counts.update(x['status'] for x in claims)
        report['passage_checks'] = claims
        s.save(output/f'{n:03d}.json', report)
        previous=schema
        if n==4:
            base=source,graph
            old_fn, = [f for f in read(folder/'functions_adopted.json') if f['id']=='get_player_season_club']
        if n==7:
            trial = span_trial(*base, schema, old_fn)
            material = {k:v for src in (base[0], source) for k,v in s.source_material(src).items()}
            s.patch_functions([old_fn], {'upsert':[trial['function_candidate']], 'tests':[],
                              'remove_ids':[], 'rationale':'Validate candidate tool in a separate library'},
                              schema, material)
            s.save(output/'season_trial.json',trial)
    cases = trial['cases']
    fields = ('bound_call','source_name_call','reject_single_year','reject_other_season','reject_numeric_parent')
    summary = {'plans':dict(counts), 'span_cases':len(cases), **{k:sum(c[k] for c in cases) for k in fields},
               'manifest_sha256':sha(train/'manifest.json'), 'runner_sha256':sha(Path(__file__)),
               'planner_sha256':sha(Path(__file__).resolve().parents[1]/'src/fibo_hybridqa/schema_plans_v6.py'),
               'identity_before':len(trial['identity_before']), 'identity_after':len(trial['identity_after']),
               'shape_violations':len(trial['shape_violations']), 'legacy_calls':trial['legacy_calls'],
               'paths':dict(Counter(p['status'] for p in trial['row_paths'])),
               'scope':'offline training graph diagnostics, no QA scores or kernel updates'}
    s.save(output/'summary.json',summary)
    print(summary)
    if (len(cases)!=5 or not all(summary[k]==5 for k in fields) or summary['identity_after']
            or summary['shape_violations'] or summary['paths']!={'witnessed':20}
            or not trial['legacy_calls'][0] or trial['legacy_calls'][0]!=trial['legacy_calls'][1]):
        raise SystemExit('Season trial did not pass all fixture checks')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
