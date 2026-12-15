"""Diagnose v6 cardinality conflicts on source evidence and test disposable revisions."""
import argparse
from collections import Counter
from pathlib import Path

from rdflib import Graph
from audit_domain_kernel_v6 import training_sources
from study_evidence_fusion_v6 import inputs, projections, unpack, ROLES
from study_linkml_v6 import PREPARED, read, write
from study_slot_binding_v6 import build, HYBRIDQA_ROOT
from fibo_hybridqa.constraint_diagnosis_v6 import (
    authorize, decision, reference_repairs, bounded_variant, one_limit, row_evidence, source_partitions,
)
from fibo_hybridqa.dependency_replay_v6 import Replay, explicit_graph
from fibo_hybridqa.evidence_fusion_v6 import (
    add_role, eligible, row_graph, segments, violations, relaxed,
)
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.hybridqa_data import adapt_source, page_key
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.schema_policy_v6 import check_schema
from fibo_hybridqa.sequential_schema_v4 import digest, source_material
from fibo_hybridqa.spires_v6 import compile_function

# Targeted external stress cases, selected after seeing headers/cell patterns.
EXTRA = ('2011_Korea_National_League_0', '2012_Korea_National_League_0',
         '2012_Thai_Division_2_League_Bangkok_&_field_Region_0')


def targets():
    for group, source in inputs():
        if group != 'national':
            yield 'development' if group == 'development' else 'extra', source
    root = HYBRIDQA_ROOT/'WikiTables-WithLinks'
    for uid in EXTRA:
        yield 'challenge', adapt_source(read(root/'tables_tok'/(uid+'.json')),
                                       read(root/'request_tok'/(uid+'.json')), 'diagnosis')


def stress(src, subject, obj, parts, role):
    """Change one evidence channel at a time while keeping extracted object strings fixed."""
    variants = {}
    cells = src['table']['cells']
    wrong = [dict(c, raw_text='Location') if c['column']==obj['column'] and not c['row'] else c
             for c in cells]
    variants['wrong_header'] = dict(src, table=dict(src['table'], cells=wrong)), obj
    pages = [dict(p, linked_cells=[]) if p.get('wiki_id')==obj['links'][0] else p
             for p in src['paragraphs']]
    variants['withdraw_anchor'] = dict(src, paragraphs=pages), obj
    for mode, links in [('duplicate_link', [obj['links'][0]]*len(parts)),
                        ('swapped_links', list(reversed(obj['links'])))]:
        changed = dict(obj, links=links)
        new = [changed if c['id']==obj['id'] else c for c in cells]
        variants[mode] = dict(src, table=dict(src['table'], cells=new)), changed
    return {k:row_evidence(source, subject, target, parts, role)['reason']
            for k,(source,target) in variants.items()}


def collect(sc, index, tools, material):
    plans = {t: compile_function(sc, tools[t]) for t in ('ground', 'sponsor')}
    excluded = {r['page_key'] for p in read(PREPARED/'selection_manifest.json')['splits'].values()
                for r in p['selection']}
    rows, graphs, groups, skipped = [], {}, {}, []
    for group, src in targets():
        page = page_key(src['table'])
        if page in excluded or groups.setdefault(page, group) != group:
            raise ValueError('Source leakage')
        cells, pages = unpack(src)
        for task, cols, mode in projections(index, plans, src, cells[0]):
            role, fields = ROLES[task]
            for i, row in cells.items():
                if not i or any(cols[k] not in row for k in fields):
                    continue
                subject, obj = (row[cols[k]] for k in fields)
                parts = segments(obj, role)
                if len(parts) < 2 or any(q for _, q in parts):
                    if len(obj['links']) > 1 or len(parts) > 1:
                        skipped.append(dict(group=group, cell=obj['id'], parts=parts))
                    continue
                if mode != 'bound':
                    graph = Graph()
                    add_role(graph, subject, cells[0][subject['column']]['raw_text'], pages, expanded=True)
                    if mode != 'club_view' or subject['id'] not in eligible(graph):
                        skipped.append(dict(group=group, cell=obj['id'], reason='missing_role_evidence'))
                        continue
                graph = row_graph(sc, tools[task], src, subject, obj, role, fields, parts)
                issues = violations(sc, graph)
                rule = one_limit(sc, role)
                if len(issues) != 1 or issues[0]['constraint'] != rule['id']:
                    raise ValueError('Expected one reproducible maximum violation')
                report = row_evidence(src, subject, obj, parts, role)
                if report['reason']=='supported':
                    report['stress'] = stress(src, subject, obj, parts, role)
                report.update(group=group, rule=rule['id'], original=issues, graph=digest(graph),
                              function=digest(tools[task]))
                rows.append(report)
                graphs[obj['id']] = (graph, tools[task], subject['raw_text'])
                material[obj['id']] = obj['raw_text']
    return rows, graphs, skipped


def archive(train, sources):
    contexts = {}
    for n in range(1, 36):
        folder = train/'questions'/f'{n:03d}'
        saved = read(folder/'graph_adopted.json')
        sc = read(folder/'schema_adopted.json')
        probes = read(folder/'new_probes.json')
        receipt = read(folder/'result.json')
        if (saved['context_id'] not in sources or saved['schema_sha256'] != digest(sc)
                or receipt.get('new_probes_sha256', digest(probes)) != digest(probes)):
            raise ValueError('Training archive mismatch')
        base = explicit_graph(saved)
        if any(explicit_graph(p['graph']) != base for p in probes):
            raise ValueError('Changed execution fixture')
        contexts[n] = (base, [{k: p[k] for k in ('function_id', 'arguments')} for p in probes],
                       sources[saved['context_id']])
    return contexts


def role_errors(graph, src, labels):
    cells = {c['id']: c for c in src['table']['cells']}
    headers = {c['column']: c['raw_text'].strip().casefold() for c in cells.values() if not c['row']}
    rejected = []
    for f in graph['object_facts']:
        valid = labels.get(f['predicate'])
        if not valid or not valid.intersection(headers.values()):
            continue
        cited = {headers[c['column']] for ref in f['evidence'] if (c := cells.get(ref['source_id']))
                 and c['row'] and c['raw_text'] == ref['quote']}
        if cited and not cited.intersection(valid):
            rejected.append(f['id'])
    return rejected


def scope_checks(sc, graph, rule, subject, facts, partitions):
    """One projection per source. Never mutate the original stadium or invent a replacement key."""
    focused = {f['id'] for f in facts}
    checks = []
    for partition in partitions:
        view = dict(graph, object_facts=[f for f in graph['object_facts']
                    if f['id'] not in focused or f['id'] == partition['fact']])
        issues = violations(sc, view)
        checks.append(not any(v['entity'] == subject and v['constraint'] == rule for v in issues))
    return checks


def historical(sc, contexts, labels, sponsor):
    limits = {r['id']: r for r in sc['constraints'] if r['kind']=='max_cardinality' and r['count']==1}
    reports, calls = [], []
    for n, (graph, _, src) in contexts.items():
        issues = [v for v in violations(sc, graph) if v['constraint'] in limits]
        if not issues:
            continue
        wrong = set(role_errors(graph, src, labels))
        clean = dict(graph, object_facts=[e for e in graph['object_facts'] if e['id'] not in wrong])
        after = violations(sc, clean)
        # Test the tempting alternative of changing every conflicted maximum to two.
        affected = {issue['constraint'] for issue in issues}
        loose = dict(sc, constraints=[dict(r, count=2) if r['id'] in affected else r
                                      for r in sc['constraints']])
        hidden = violations(loose, graph)
        for issue in issues:
            rule, subject = issue['constraint'], issue['entity']
            role = limits[rule]['property_id']
            facts = [e for e in graph['object_facts'] if e['predicate']==role and e['subject']==subject]
            report = dict(round=n, rule=rule, role=role, entity=subject, size=len(facts),
                          facts=[e['id'] for e in facts], action='review', masked_by_two=issue not in hidden)
            bad = sorted(wrong.intersection(report['facts']))
            if bad and issue not in after:
                report.update(action='review_extraction', offending=bad)
            elif parts := source_partitions(src, facts):
                checks = scope_checks(sc, graph, rule, subject, facts, parts)
                if all(checks):
                    report.update(action='review_alignment', partitions=parts, checks=checks)
            reports.append(report)
        for e in graph['object_facts']:
            if e['id'] not in wrong or e['predicate'] != 'teamShirtSponsor':
                continue
            name, = [v['value'] for v in graph['data_facts']
                     if v['subject']==e['subject'] and v['predicate']=='teamLabel']
            a, b = [run_function(sponsor, {'team_label': name}, sc, enrich(sc, g), prepared=True)
                    for g in (graph, clean)]
            remaining = [x for x in clean['object_facts'] if x['predicate']==e['predicate']
                         and x['subject']==e['subject']]
            supported = {x['id'] for x in remaining}
            calls.append(dict(round=n, fact=e['id'], before=a['value'], after=b['value'],
                              removed=e['id'] in a['fact_ids'] and e['id'] not in b['fact_ids'],
                              preserved=supported.issubset(b['fact_ids']) and len(b['value'])==len(supported)))
    return reports, calls


def replay(sc, variant, library, contexts):
    base = {n: (g, probes) for n, (g, probes, _) in contexts.items()}
    incremental = Replay()
    incremental.advance(sc, library, base, full=True)
    _, original = incremental.fingerprints()
    changes = incremental.advance(variant, library, base)
    oracle = Replay()
    oracle.advance(variant, library, base, full=True)
    if oracle.fingerprints() != incremental.fingerprints():
        raise ValueError('Selective replay diverged from full recomputation')
    _, final = oracle.fingerprints()
    return dict(calls=len(original), changed=sum(original[k]!=final[k] for k in original),
                baseline=Counter(r['status'] for r in original.values()),
                rebuilt=len(changes['builds']), executed=len(changes['events']), full_equality=True)


def compare(sc, rows, graphs, policy, variant):
    unbounded = relaxed(sc, policy['role'])
    dev = [r for r in rows if r['role']==policy['role'] and r['group']=='development']
    # Freeze support before attaching any downstream evaluation results.
    dev = [dict(r) for r in dev]
    retractions = []
    for r in rows:
        if r['role'] != policy['role']:
            continue
        graph, fn, name = graphs[r['source']]
        r['unbounded_pass'] = not violations(unbounded, graph)
        r['bounded_pass'] = not violations(variant, graph)
        r['authorization'] = authorize(sc, variant, policy, dev, r, graph, fn)
        r['scoped_pass'] = r['authorization'] == 'eligible'
        if r['scoped_pass']:
            param, = fn['parameters']
            res = run_function(fn, {param['name']: name}, variant, enrich(variant, graph), prepared=True)
            edges = {f['id'] for f in graph['object_facts']}
            r['verified'] = set(res['value'])==set(r['names']) and edges.issubset(res['fact_ids'])
            if not r['verified']:
                raise ValueError('Failed multi-value function replay')
            # Withdraw all but one source family. The data and tool body are deliberately unchanged.
            remaining = [x for x in dev if x['family']==r['family']]
            result = authorize(sc, variant, policy, remaining, r, graph, fn)
            raw = run_function(fn, {param['name']: name}, sc, enrich(sc, graph), prepared=True)
            retractions.append(dict(source=r['source'], authorization=result,
                                    still_returns=raw['value']==res['value'],
                                    violation=bool(violations(sc, graph))))
            if result == 'eligible':
                raise ValueError('Withdrawn evidence still authorizes projection')
    return retractions


def run(train, out, upstream):
    if any(out.resolve().is_relative_to(p.resolve()) for p in (train, PREPARED, HYBRIDQA_ROOT)):
        raise ValueError('Use an independent output')
    out.mkdir(parents=True, exist_ok=False)
    manifest, sources = training_sources(train)
    if manifest['indices'] != list(range(1,36)):
        raise ValueError('Expected 35 rounds')
    contexts = archive(train, sources)
    material = {k:v for src in sources.values() for k,v in source_material(src).items()}
    sc, index, _, tools = build(train, manifest['indices'], sources)
    library = read(train/'questions/035/functions_adopted.json')
    tools['ground'] = next(fn for fn in library if fn['id']=='get_club_home_ground')
    rows, graphs, skipped = collect(sc, index, tools, material)
    write(out/'skipped.json', skipped)
    reference = {n: reference_repairs(upstream, n) for n in sorted({r['size'] for r in rows})}
    write(out/'upstream.json', reference)
    print('Source cases', Counter((r['group'], r['reason']) for r in rows), flush=True)
    # Diagnose round 35 using only earlier role-header evidence.
    _, prior, _, _ = build(train, manifest['indices'][:-1], sources)
    historical_rows, removals = historical(sc, contexts, {'teamShirtSponsor': prior.headers['teamShirtSponsor']},
                                           tools['sponsor'])
    write(out/'history.json', dict(conflicts=historical_rows, withdrawals=removals))
    print('Historical conflicts', Counter(r['action'] for r in historical_rows), flush=True)
    policies = {}
    for role in ('homeGround', 'teamShirtSponsor'):
        dev = [r for r in rows if r['group']=='development' and r['role']==role]
        choice = decision(sc, role, dev)
        candidate = choice['candidate']
        variant = sc
        if candidate > 1:
            ev = [dict(source_id=k, quote=material[k]) for k in choice['witnesses'][candidate]]
            variant = bounded_variant(sc, role, candidate, ev)
            check_schema(variant, material)
            choice['trial_rule'] = next(r for r in variant['constraints'] if r['id']==choice['rule'])
            choice['replay'] = replay(sc, variant, library, contexts)
        choice['without_family'] = {f: decision(sc, role, [r for r in dev if r['family']!=f])['candidate']
                                     for f in sorted({r['family'] for r in dev})}
        choice['sensitivity'] = {k: decision(sc, role, dev, k)['candidate'] for k in (2,3,4)}
        choice['withdraw_all'] = decision(sc, role, [])['candidate']
        choice['trial_sha256'] = digest(variant)
        choice['retractions'] = compare(sc, rows, graphs, choice, variant)
        policies[role] = choice
    write(out/'proposals.json', policies)
    write(out/'cases.json', rows)
    summary = dict(schema=digest(sc), historical=Counter(r['action'] for r in historical_rows),
                   masked_by_two=sum(r['masked_by_two'] for r in historical_rows),
                   stress={k:dict(Counter(r['stress'][k] for r in rows if r.get('stress')))
                           for k in sorted({k for r in rows for k in r.get('stress',{})})},
                   removed=sum(r['removed'] for r in removals), retained=sum(r['preserved'] for r in removals),
                   candidate_limits={k:v['candidate'] for k,v in policies.items()}, groups={})
    for group in sorted({r['group'] for r in rows}):
        subset = [r for r in rows if r['group']==group]
        summary['groups'][group] = dict(cases=len(subset), reasons=Counter(r['reason'] for r in subset),
            minimum_deletions=sum(r['size']-1 for r in subset),
            multiple_optima=sum(len(reference[r['size']])>1 for r in subset),
            **{k:sum(bool(r.get(k)) for r in subset) for k in
               ('unbounded_pass','bounded_pass','scoped_pass','verified')})
    write(out/'summary.json', summary)
    print(summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reference-rules', type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output, args.reference_rules)
