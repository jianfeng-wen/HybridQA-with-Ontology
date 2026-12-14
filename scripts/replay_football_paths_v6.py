"""Offline integration checks on the fixed, local football training chain, without QA labels."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read, sha
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.football_paths_v6 import extraction_plan, reconcile, row_paths
from fibo_hybridqa.graph_identity_v6 import canonicalize_fact_ids
from fibo_hybridqa.matching_policy_v6 import canonical_text
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.physical_units_v6 import check_graph
from run_hybridqa_function_v6 import replay_probes


def materialize(source, schema, graph):
    # Exclude old inferred triples before changing their premises. Do not regenerate raw LLM output.
    derived = {item['fact_id'] for item in graph.get('axiom_derivations', [])}
    base = {k:graph[k] for k in ('entities', 'object_facts', 'data_facts', 'issues')}
    for k in ('object_facts','data_facts'):
        base[k] = [f for f in base[k] if f['id'] not in derived]
    updated, report = reconcile(schema, source, base)
    canonicalize_fact_ids(updated, source['context_id'])
    check_graph(updated, schema, s.source_material(source))
    return updated, report


def program_checks(n, source, graph, schema, functions, original, local_schema):
    cells = {(c['row'], c['column']):c for c in source['table']['cells']}
    reports = []

    def text(r, c):
        return cells[r,c]['raw_text']

    def check(name, args, expected, case, data=graph):
        result = run_function(functions[name], args, schema, data)
        values = result['value']
        # Ignore punctuation spacing in parenthesized acronyms, but not extra list elements.
        def normalized(items):
            return [canonical_text(str(x)).replace('( ', '(').replace(' )', ')') for x in items]
        ok = normalized(values) == normalized(expected) and (not expected or bool(result['fact_ids']))
        reports.append({'case':case, 'function':name, 'passed':ok, 'actual':values, 'expected':expected,
                        'support':result['fact_ids']})

    if n == 4:
        args = dict(player_name=text(1, 1), season_year=int(text(1, 0)))
        probe = next(f for f in graph['object_facts'] if f['predicate']=='seasonClub' and
                     cells[1,2]['id'] in {e['source_id'] for e in f['evidence']})
        names = [f['value'] for f in graph['data_facts']
                 if f['subject']==probe['object'] and f['predicate']=='clubName']
        if len(names) != 1 or text(1,2) not in names[0]:
            raise ValueError('Ambiguous club fixture')
        check('get_player_season_club', args, names, 'season')
        check('get_player_season_club', dict(args, season_year=int(text(2, 0))), [], 'other_season')
    if n == 22:
        check('get_players_by_club', {'club_name':text(1,2).split(',')[0].strip()}, [text(1,1)], 'table_alias')
        check('get_goals_for_player_of_club_by_nickname_and_region',
              {'club_nickname':'Los Leones', 'club_region':'Basque Country'},
              [float(text(1,5))], 'linked_nickname_to_goals')
    if n == 27:
        check('get_stadium_by_expressway_cutting_neighborhood', {'expressway_name':'Damansara-Puchong Expressway'},
              [text(2,3)], 'linked_location_to_stadium')
        check('get_club_home_ground', {'club_name':text(11,0) + ' FA'}, [text(11,3)], 'linked_ground')
    if n == 35:
        for row in range(1,13):
            sponsor = text(row, 4).strip()
            check('get_shirt_sponsor_by_team', {'team_label':text(row,0)}, [sponsor] if sponsor else [],
                  'sponsor_row_' + str(row))
        args = {'stadium_name':'Likas Stadium'}
        check('get_coach_by_club_home_ground', args, [text(8,1)], 'ground_to_coach')
        check('get_coach_former_club_by_home_ground_and_country', dict(args, former_club_country='Malaysia'),
              [], 'reject_captain_biography')
        # Remove only the explicit home-match sentence and restart from the saved pre-repair graph.
        changed = deepcopy(source)
        for p in changed['paragraphs']:
            if cells[8,0]['id'] in p.get('linked_cells', []):
                p['text'] = ' . '.join(part for part in p['text'].split(' . ') if 'Likas Stadium' not in part)
        counterfactual, _ = materialize(changed, local_schema, original)
        check('get_coach_by_club_home_ground', args, [], 'home_evidence_removed', counterfactual)
    return reports


def run(train, output):
    manifest, sources = training_sources(train)
    if output.resolve().is_relative_to(train.resolve()) or manifest['indices'] != list(range(1,36)):
        raise ValueError('Use the full historical 35-round training chain and a separate output folder')
    output.mkdir(parents=True, exist_ok=False)
    final = read(train/'schema_final.json')
    library = read(train/'functions_final.json')
    functions = {f['id']:f for f in library}
    checks, probes = [], []
    counts, reasons = Counter(), Counter()
    added = 0
    for n in manifest['indices']:
        folder = train/'questions'/f'{n:03d}'
        sc = read(folder/'schema_adopted.json')
        old = read(folder/'graph_adopted.json')
        result = read(folder/'result.json')
        if old['schema_sha256'] != s.digest(sc) or old['context_id'] != result['context_id']:
            raise ValueError(f'Graph mismatch at {n}')
        if n == 35 and (sc != final or read(folder/'functions_adopted.json') != library):
            raise ValueError('Final kernel differs from last checkpoint')
        probes.extend(read(folder/'new_probes.json'))
        source = sources[old['context_id']]
        plans = extraction_plan(sc, source)
        graph, changes = materialize(source, sc, old)
        rows = row_paths(sc, source, graph)
        counts.update(r['kind'] + '_' + r['status'] for r in rows)
        added += len(changes['added_ground_links'])
        reasons.update(r['reason'] for r in changes['quarantined'])
        tests = program_checks(n, source, graph, final, functions, old, sc)
        checks.extend(tests)
        s.save(output/f'{n:03d}.json', {'context_id':old['context_id'], 'plans':plans, 'rows':rows,
            'changes':changes, 'programs':tests, 'original_graph_sha256':sha(folder/'graph_adopted.json')})
    failures = replay_probes(final, library, probes)
    summary = {'scope':'football train35 offline graph checks, no model or QA scores',
               'row_paths':dict(counts), 'added_ground_links':added, 'quarantine':dict(reasons),
               'program_checks':len(checks), 'failed':[c['case'] for c in checks if not c['passed']],
               'original_probes':len(probes), 'probe_regressions':failures,
               'selection_sha256':manifest['selection_manifest_sha256'],
               'schema_sha256':s.digest(final), 'functions_sha256':s.digest(library)}
    s.save(output/'summary.json', summary)
    print(summary)
    if summary['failed'] or failures or len(checks) != 21:
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output)
