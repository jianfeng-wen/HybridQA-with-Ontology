"""Read-only, chronological experiment on archived v6 kernels and prepared training contexts."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read, sha
from study_schema_plans_v6 import span_trial
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.domain_graph_v6 import validate_shapes
from fibo_hybridqa.domain_kernel_v6 import useful
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.graph_identity_v6 import canonicalize_fact_ids, exact_reference, normalize_graph_ids
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.program_contract_v6 import validate_program
from fibo_hybridqa.schema_impact_v6 import ImpactIndex, diagnose, key_challenge


def captain_function(parent, schema):
    """Adapt an already available direct traversal, retaining the original tool unchanged."""
    fn = deepcopy(parent)
    fn.update(id='get_captain_by_team', label='Captain listed for a team',
              description='Return the captain name recorded in this table for the supplied team label.')
    fields = {'teamShirtSponsor':'teamCaptain', 'SponsorOrganization':'Person','sponsorName':'personName'}
    for step in fn['steps']:
        args = step['arguments']
        for key in ('relation_types','property_names'):
            if key in args:
                args[key] = [fields[x] for x in args[key]]
        if 'field' in args:
            args['field'] = fields[args['field']]
    fn['schema_dependencies'] = [fields.get(k,k) for k in fn['schema_dependencies']]
    fn['evidence'] = next(p['evidence'] for p in schema['object_properties'] if p['id']=='teamCaptain')
    fn = s.FunctionDef.model_validate(fn).model_dump()
    validate_program(fn, schema)
    return fn


def pair_columns(source):
    table = source['table']
    cells = {(c['row'],c['column']):c for c in table['cells']}
    if table['header_rows'] != [0] or len(cells)!=len(table['cells']):
        raise ValueError('Ambiguous table layout')
    def col(label):
        value, = [c['column'] for c in table['cells'] if not c['row'] and
                  exact_reference(c['raw_text']) == label]
        return value
    team, captain = col('team'), col('captain')
    seen = set()
    for row in sorted({r for r,c in cells if r}):
        left, right = cells[row,team], cells[row,captain]
        key = exact_reference(left['raw_text'])
        if not key or key in seen or max(len(left['links']),len(right['links']))>1:
            raise ValueError('Ambiguous team key or multi-value cell')
        seen.add(key)
        yield left, right


def captain_view(source, schema, plan, issues):
    """A separate table-local view. No implicit sameAs between Player/Person or Club/Team."""
    columns = {p['predicate']:p['column'] for p in plan['fields']}
    if plan['status']!='candidate' or plan['association']!='Team' or plan['keys']!=['teamLabel']:
        raise ValueError('Incompatible team identity')
    expected = {cid for issue in issues if issue['kind']=='ISOLATED_ENTITY' for cid in issue['cells']}
    graph = dict(entities=[], data_facts=[], object_facts=[], issues=[])
    consumed = set()
    for team, captain in pair_columns(source):
        if (team['column'],captain['column']) != (columns['teamLabel'],columns['teamCaptain']):
            raise ValueError('Header and plan disagree')
        if captain['id'] not in expected:
            continue
        if not captain['raw_text'].strip() or exact_reference(captain['raw_text']) in ('-', 'n/a', '–'):
            raise ValueError('Missing captain')
        consumed.add(captain['id'])
        refs = []
        for c, cls, prop in [(team,'Team','teamLabel'),(captain,'Person','personName')]:
            ref = dict(source_id=c['id'], quote=c['raw_text'])
            refs.append(ref)
            key = cls+str(c['row'])
            graph['entities'].append(dict(id=key, class_id=cls, label=c['raw_text'], evidence=[ref]))
            graph['data_facts'].append(dict(id='name'+key, subject=key, predicate=prop, value=c['raw_text'],
                                            unit=None, evidence=[ref]))
        row = str(team['row'])
        graph['object_facts'].append(dict(id='role'+row, subject='Team'+row, predicate='teamCaptain',
                                          object='Person'+row, evidence=refs))
    if not expected or consumed != expected:
        raise ValueError('Unresolved issue addresses')
    view, identity = normalize_graph_ids(graph, schema, source['context_id'])
    if identity['quarantined_references'] or identity['schema_boundary_omissions'] or len(
            view['entities']) != len(graph['entities']):
        raise ValueError('Unresolved references or unexpected identity merge')
    canonicalize_fact_ids(view,source['context_id'])
    check_graph(view,schema,s.source_material(source))
    if binding_issues(schema,view) or validate_shapes(schema,enrich(schema,view))['violations']:
        raise ValueError('View failed key or shape checks')
    return view


def aligned_links(graph, team, captain):
    """Check both endpoints against the same row independently of the function's result."""
    def cites(fact, cell):
        return any(e['source_id']==cell['id'] and e['quote']==cell['raw_text'] for e in fact['evidence'])
    def endpoints(predicate, cell):
        return {f['subject'] for f in graph['data_facts'] if f['predicate']==predicate
                and f['value']==cell['raw_text'] and cites(f,cell)}
    left, right = endpoints('teamLabel',team), endpoints('personName',captain)
    return {f['id'] for f in graph['object_facts'] if f['predicate']=='teamCaptain'
            and f['subject'] in left and f['object'] in right and cites(f,captain)}


def captain_checks(fn, schema, source, graph):
    ready = enrich(schema, graph)
    checks = []
    for team, captain in pair_columns(source):
        args = {'team_label':team['raw_text']}
        expected = [captain['raw_text']] if captain['raw_text'].strip() else []
        result = run_function(fn,args,schema,ready,prepared=True)
        matches = aligned_links(ready,team,captain)
        cited = sorted(matches.intersection(result['fact_ids']))
        checks.append({'row':team['row'], 'expected':expected, 'actual':result['value'],
                       'cited_role_facts':cited, 'ok':expected==result['value'] and (not expected or bool(cited))})
    return checks


def captain_controls(fn, schema, source, graph):
    """Intervene only on copied edges. The source and original graph stay fixed."""
    rows = list(pair_columns(source))
    supported = []
    for team, person in rows:
        refs = [f for f in graph['object_facts'] if f['predicate']=='teamCaptain'
                and any(e['source_id']==person['id'] for e in f['evidence'])]
        if len(refs)==1 and person['raw_text'].strip():
            supported.append((team,person,refs[0]))
    if len(supported)<2:
        raise ValueError('Two distinct captain links are required for controls')
    (team,person,first),(_,other,second) = supported[:2]
    if person['raw_text']==other['raw_text'] or first['subject']==second['subject']:
        raise ValueError('Ambiguous negative control')
    args = dict(team_label=team['raw_text'])
    def evaluate(replacement):
        changed = deepcopy(graph)
        changed['object_facts'] = [f for f in changed['object_facts'] if f['id']!=first['id']]
        if replacement is not None:
            changed['object_facts'].append(dict(first,object=replacement))
        return run_function(fn,args,schema,changed)['value'], aligned_links(changed,team,person)
    removed, _ = evaluate(None)
    swapped, supported = evaluate(second['object'])
    return dict(synthetic=True, removed_abstains=removed==[],
                swapped_returns_other=swapped==[other['raw_text']], swapped_detected=not supported)


def compare_calls(folder, schema, library, old, candidate):
    """Replay on a disposable union for the view stress test, never publish that union."""
    base = {k:v for k,v in old.items() if k not in ('context_id','schema_sha256')}
    before, after = enrich(schema,base), enrich(schema,candidate)
    checks = []
    for receipt in read(folder/'new_probes.json'):
        fn = library[receipt['function_id']]
        if receipt['definition_sha256']!=s.digest(fn) or s.digest(receipt['graph'])!=s.digest(base):
            raise ValueError('Historical receipt differs from the executable fixture')
        a,b = [run_function(fn,receipt['arguments'],schema,g,prepared=True) for g in (before,after)]
        checks.append({'function':fn['id'], 'arguments_sha256':s.digest(receipt['arguments']),
                       'equal':s.digest(a['value'])==s.digest(b['value']),
                       'supported':not useful(a['value']) or bool(b['fact_ids'])})
    return checks


def before_repair(mode, result, schema, source, old):
    """Hold the later S and candidate program fixed. Vary only G."""
    fn = result['function_candidate']
    if mode=='separate_view':
        return sum(c['ok'] and bool(c['expected']) for c in captain_checks(fn,schema,source,old))
    ready = enrich(schema,old)
    correct = 0
    for case in result['cases']:
        args = {'player_name':case['source_name'], 'season_label':case['period']['label']}
        res = run_function(fn,args,schema,ready,prepared=True)
        correct += int(res['value']==[case['expected']] and bool(res['fact_ids']))
    return correct


def trial(match, issues, source, old, schema, library):
    plan = match['plan']
    fields = {p['predicate'] for p in plan['fields']}
    if plan['association']=='TopScorerRecord' and 'topScorerSeasonLabel' in fields:
        result = span_trial(source, old, schema, library['get_player_season_club'])
        ok = ('bound_call','source_name_call','reject_single_year','reject_other_season','reject_numeric_parent')
        targets = {issue['subject'] for issue in issues}
        if (not targets or not targets <= set(result['replaced_ids']) or len(targets)!=len(result['cases'])
                or result['identity_after'] or result['shape_violations']
                or not all(c[k] for c in result['cases'] for k in ok)
                or not all(x['status']=='witnessed' for x in result['row_paths'])):
            raise ValueError('Season candidate failed source, key, shape or execution checks')
        return 'retyped_copy',result,result['graph_candidate']
    if plan['association']=='Team' and {'teamLabel','teamCaptain'}<=fields:
        view = captain_view(source,schema,plan,issues)
        fn = captain_function(library['get_shirt_sponsor_by_team'],schema)
        checks = captain_checks(fn,schema,source,view)
        if not checks or not all(c['ok'] for c in checks):
            raise ValueError('Captain view failed row checks')
        union = deepcopy(old)
        for kind in ('entities','object_facts','data_facts'):
            union[kind].extend(view[kind])
        return 'separate_view',dict(function_candidate=fn, graph_candidate=view, cases=checks),union
    raise ValueError('No validated adapter for this plan')


def run(train, output):
    manifest, sources = training_sources(train)
    if (output.resolve().is_relative_to(train.resolve()) or not manifest['indices']
            or manifest['indices']!=sorted(set(manifest['indices']))):
        raise ValueError('Use an ordered historical chain and a new sibling output')
    output.mkdir(parents=True, exist_ok=False)
    index, counts = ImpactIndex(), Counter()
    trials, reviews, transfers = [], [], []
    states = {}
    archived = {}
    contexts = set()
    material = {}
    previous_lib = None
    view_tool = None
    for n in manifest['indices']:
        folder = train/'questions'/f'{n:03d}'
        record = read(folder/'result.json')
        schema, functions = read(folder/'schema_adopted.json'),read(folder/'functions_adopted.json')
        graph = read(folder/'graph_adopted.json')
        if (record['sequence']!=n or graph['context_id']!=record['context_id'] or
                graph['schema_sha256']!=s.digest(schema) or (previous_lib is not None and
                (record['previous_schema_sha256']!=s.digest(index.previous) or
                 record['previous_functions_sha256']!=s.digest(previous_lib)))):
            raise ValueError(f'Broken history at round {n}')
        source = sources[record['context_id']]
        if source['context_id'] in contexts:
            raise ValueError('This experiment requires distinct contexts')
        contexts.add(source['context_id'])
        if source['table']['header_rows']!=[0]:
            raise ValueError('This experiment requires verified single-row headers')
        material.update(s.source_material(source))
        library = {fn['id']:fn for fn in functions}
        preceding = index.previous
        decision = index.advance(schema,compare=True)
        counts['prior_pairs'] += decision['possible_prior_contexts']
        counts['header_pairs'] += len(decision['header_candidates'])
        if view_tool is not None:
            headers = {exact_reference(c['raw_text']) for c in source['table']['cells'] if not c['row']}
            if {'team','captain'} <= headers:
                checks = captain_checks(view_tool,schema,source,graph)
                controls = captain_controls(view_tool,schema,source,graph)
                transfers.append(dict(sequence=n, checks=checks, tool_hash=s.digest(view_tool),
                                      controls=controls))
        for origin in sorted(set(decision['migration_review']) | {m['origin'] for m in decision['selected']}):
            counts['old_graph_pairs'] += 1
            base_folder, base_hash = archived[origin]
            old = read(base_folder/'graph_adopted.json')
            if s.digest(old)!=base_hash:
                raise ValueError('Archived graph changed')
            if origin in decision['migration_review']:
                challenges = [key_challenge(preceding,schema,old,b['id'])
                              for b in decision['signature_changes'] if 'primary_key' in b.get('fields', [])]
                reviews.append(dict(sequence=n, origin=origin, changes=decision['signature_changes'],
                                    synthetic_controls=[c for c in challenges if c],
                                    bindings_after=binding_issues(schema,old), action='defer_migration'))
                continue
            for match in decision['selected']:
                if match['origin']!=origin:
                    continue
                receipt = dict(sequence=n, origin=origin, issues=match['issue_ids'], plan=match['plan']['association'])
                past = sources[old['context_id']]
                pending = [x for x in index.history[origin][1] if x['id'] in match['issue_ids']]
                try:
                    fields = {v['predicate'] for v in match['plan']['fields']}
                    for prop in schema['data_properties'] + schema['object_properties']:
                        if prop['id'] in fields:
                            s.check_evidence(prop['evidence'],material)
                    mode, result, candidate = trial(match,pending,past,old,schema,library)
                    fn = result['function_candidate']
                    if fn['id'] in library:
                        raise ValueError('Cannot replace an existing tool')
                    s.patch_functions([],dict(upsert=[fn],remove_ids=[],tests=[],
                                      rationale='Validate an offline candidate'),schema,material)
                    calls = compare_calls(base_folder,schema,library,old,candidate)
                    if not calls or not all(c['equal'] and c['supported'] for c in calls):
                        raise ValueError('Prior execution regression or no retained calls')
                    before = before_repair(mode,result,schema,past,old)
                    receipt.update(status=mode, cases=len(result['cases']), prior_calls=calls,
                                   supported_before=before, supported_after=len(result['cases']),
                                   tool_hash=s.digest(fn), graph_hash=s.digest(result['graph_candidate']))
                    for issue in pending:
                        states[issue['id']].update(experimental_status=mode, reviewed_at=n)
                    if mode=='separate_view':
                        view_tool = deepcopy(fn)
                    s.save(output/f'{n:03d}_from_{origin:03d}.json',result)
                except (ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
                    receipt.update(status='review', reason=str(exc)[:400])
                trials.append(receipt)
        issues = diagnose(schema,source,graph)
        for issue in issues:
            states[issue['id']] = dict(origin=n, kind=issue['kind'], experimental_status='unresolved')
        counts.update(x['kind'] for x in issues)
        index.register(n,source,graph,issues)
        archived[n] = folder,s.digest(graph)
        previous_lib = functions
        s.save(output/f'{n:03d}.json',dict(sequence=n, source=source['context_id'], schema_hash=s.digest(schema),
               functions_hash=s.digest(functions), graph_hash=s.digest(graph), routing=decision, issues=issues))
    if previous_lib != read(train/'functions_final.json') or index.previous != read(train/'schema_final.json'):
        raise ValueError('Historical chain does not end at the recorded kernel')
    s.save(output/'ledger.json',states)
    summary = dict(scope='Historical train snapshots. No model, QA scoring, or production update.',
                   experimental_status=dict(Counter(x['experimental_status'] for x in states.values())),
                   implementation={p.name:sha(p) for p in [Path(__file__), Path(__file__).with_name('study_schema_plans_v6.py'),
                       *[Path(__file__).resolve().parents[1]/'src/fibo_hybridqa'/name for name in
                         ('schema_plans_v6.py','schema_impact_v6.py','oak_runtime_v6.py')]]},
                   manifest_sha256=sha(train/'manifest.json'), selection_sha256=manifest['selection_manifest_sha256'],
                   rounds=len(archived), counts=dict(counts), routing_equals_exhaustive=True,
                   trials=trials, signature_reviews=reviews, later_view_tool_checks=transfers)
    s.save(output/'summary.json',summary)
    print(dict(counts), [(r['sequence'],r['origin'],r['status'],r.get('reason')) for r in trials],
          [(x['sequence'],sum(c['ok'] for c in x['checks']),len(x['checks'])) for x in transfers])
    if (any(r['status']=='review' for r in trials)
            or any(not c['ok'] for x in transfers for c in x['checks'])
            or any(not all(x['controls'].values()) for x in transfers)):
        raise SystemExit(1)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
