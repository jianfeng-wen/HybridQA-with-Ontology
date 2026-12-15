"""Offline study of conditional roles, cardinality and dated evidence on HybridQA."""
import argparse
from collections import Counter, defaultdict
import hashlib
from importlib.metadata import version
from pathlib import Path
import re

from csvw import Column
from rdflib import Graph, RDF

from audit_domain_kernel_v6 import training_sources
from study_linkml_v6 import PREPARED, mentions, read, write
from study_dependency_replay_v6 import fill_gap
from fibo_hybridqa.dependency_replay_v6 import execute, explicit_graph
from study_slot_binding_v6 import build, cohort, HYBRIDQA_ROOT
from fibo_hybridqa.evidence_fusion_v6 import (
    NS, SIZE, YEAR, VENUE, SEPARATOR, add_role, dated, eligible, linked, lookup, needs_review,
    local_anchors, observe, passage_candidates, relaxed, row_graph, segments, violations,
)
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.hybridqa_data import adapt_source, page_key
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.sequential_schema_v4 import digest, source_material
from fibo_hybridqa.spires_v6 import compile_function

EXTRA = re.compile(r'^\d{4}_(?:Norwegian_First_Division|Adeccoligaen|Superettan|Allsvenskan)_\d+$')
NEGATIVE = {'1990_FIFA_World_Cup_discipline_1', '2013_CONCACAF_Gold_Cup_disciplinary_record_2',
            'UEFA_Euro_1996_0', 'UEFA_Euro_2004_0', 'UEFA_Euro_2016_0'}
ROLES = {'ground': ('homeGround', ('clubName', 'stadiumName')),
         'sponsor': ('teamShirtSponsor', ('teamLabel', 'sponsorName')),
         'captain': ('teamCaptain', ('teamLabel', 'personName'))}


def inputs():
    for src, _ in cohort():
        yield 'development', src
    root = HYBRIDQA_ROOT/'WikiTables-WithLinks'
    for path in sorted((root/'tables_tok').glob('*.json')):
        if EXTRA.fullmatch(path.stem) or path.stem in NEGATIVE:
            yield ('national' if path.stem in NEGATIVE else 'extra',
                   adapt_source(read(path), read(root/'request_tok'/path.name), 'fusion'))


def unpack(src):
    cells = defaultdict(dict)
    for c in src['table']['cells']:
        cells[c['row']][c['column']] = c
    pages = {a['wiki_id']: a for a in src['paragraphs'] if a['kind'] == 'linked_passage'}
    return cells, pages


def column(headers, names):
    found = [k for k, c in headers.items() if c['raw_text'].strip().casefold() in names]
    return found[0] if len(found) == 1 else None


def roles(batch, out):
    initial, evidence = Graph(), Graph()
    entries, linked_ids = [], {}
    ids = defaultdict(dict)
    for group, src in batch:
        cells, pages = unpack(src)
        j = column(cells[0], {'club', 'team'})
        if j is None:
            continue
        for i, row in cells.items():
            if i and j in row and row[j]['raw_text'].strip():
                entries.append((src['table'], row[j]))
                add_role(initial, row[j], cells[0][j]['raw_text'], pages)
                add_role(evidence, row[j], cells[0][j]['raw_text'], pages, expanded=True)
                page = linked(row[j], pages)
                if page:
                    linked_ids[row[j]['id']] = page['wiki_id']
                ids[group][row[j]['id']] = cells[0][j]['raw_text'].casefold()
    direct = eligible(initial)
    extended = eligible(evidence)
    local_anchors(evidence, entries)
    evidence.serialize(out/'roles.ttl', format='turtle')
    approved = eligible(evidence)
    if approved != eligible(Graph().parse(out/'roles.ttl')):
        raise ValueError('Persisted role evidence diverged')
    write(out/'permissions.json', sorted(approved))
    counts = {}
    for k, v in ids.items():
        accepted = approved.intersection(v)
        distinct = {linked_ids[i] for i in v if i in linked_ids}
        counts[k] = dict(rows=len(v), club_header=sum(h == 'club' for h in v.values()),
                         direct=len(direct.intersection(v)), extended=len(extended.intersection(v)),
                         approved=len(accepted), missing_page=len(set(v)-linked_ids.keys()),
                         distinct_links=len(distinct),
                         approved_distinct_links=len({linked_ids[i] for i in accepted if i in linked_ids}))
    return approved, counts


def csvw_split(text):
    match = SEPARATOR.search(text)
    if not match:
        return [text]
    return Column(name='value', separator=match[0]).read(text)


# Development annotations by zero-based sorted distinct cell string. Token spans are half-open.
# Only for scoring. A digest guards against applying these offsets to a changed corpus.
CHECKSUM = '37de66cbfdcb34a40857f41c1d99a3a89b8183f782e94b741e2ca61445c5c89e'
SPANS = {
    0: '0:2 3:5 6:', 1: '0:1 5:6 10:12', 2: '0:1 2:', 3: '0:2 2:4 4:', 5: '0:2 3:4 5:',
    6: '0:1 2:', 7: '0:', 8: '0:3 6:10', 9: '0:2 2:', 10: '0:2 2:', 11: '0:2', 12: '0:1 2:',
    14: '0:2 3:', 15: '0:2 2:', 16: '0:3 4:', 17: '0:2 3:', 18: '0:3', 20: '0:1 2:6 7:',
    21: '0:1 2:', 22: '0:2', 23: '0:3', 24: '0:2 3:', 25: '0:2', 26: '0:2', 27: '0:2 3:',
    28: '0:4', 29: '0:1 1:', 30: '0:1 2:', 31: '0:2 3:6 7:9 10:', 32: '0:4 4:',
    33: '0:1 2:', 34: '0:3', 35: '0:', 36: '0:', 37: '0:4 4:', 38: '0:2 3:', 39: '0:2',
    40: '0:2 2:', 41: '0:1 1:', 42: '0:', 43: '0:7', 44: '0:1 2:3 4:', 45: '0:4',
    47: '0:2', 48: '0:2', 49: '0:1 2:3 4:',
}


def score_segments(samples):
    if hashlib.sha256('\n'.join(sorted(samples)).encode()).hexdigest() != CHECKSUM:
        raise ValueError('Re-label this changed development sample before scoring')
    counts = defaultdict(Counter)
    audit = []
    for n, text in enumerate(sorted(samples)):
        cell, role = samples[text]
        parts = segments(cell, role)
        predictions = dict(csvw=csvw_split(text), regex=SEPARATOR.split(text),
                           contextual=[name for name, _ in parts])
        item = dict(index=n, cell=cell['id'], predictions=predictions, mentions=parts)
        audit.append(item)
        if n not in SPANS:
            continue
        words = text.split()
        expected = []
        for span in SPANS[n].split():
            start, end = span.split(':')
            expected.append(' '.join(words[int(start):int(end or len(words))]))
        item['expected'] = expected
        for method, guess in predictions.items():
            counts[method]['exact' if guess == expected else 'wrong' if guess else 'review'] += 1
    return dict(distinct=len(samples), reviewed=len(SPANS), scores=counts), audit


def projections(index, plans, src, headers):
    """Only retry missing slots. Never override a collision, unsupported role or type conflict."""
    for task, plan in plans.items():
        decision = index.bind(plan, src)
        if decision['status'] == 'bound':
            yield task, decision['columns'], 'bound'
            continue
        if decision['status'] != 'missing':
            continue
        role, (key, name) = ROLES[task]
        missing = [k for k, c in decision['candidates'].items() if not c['columns']]
        if not index.witnesses[role]:
            continue
        if task in ('sponsor', 'captain') and missing == [key]:
            j = column(headers, {'club'})
            if j is not None:
                yield task, {key: j, name: decision['candidates'][name]['columns'][0]}, 'club_view'
        if task == 'ground' and missing == [name]:
            j = column(headers, {'home stadium', 'home venue', 'arena', 'ground', 'venue'})
            if j is not None:
                yield task, {key: decision['candidates'][key]['columns'][0], name: j}, 'venue_view'


def check_function(sc, fn, src, subject, obj, role, fields, parts, patched):
    if any(q for _, q in parts):
        return dict(status='qualified_only')
    try:
        graph = row_graph(sc, fn, src, subject, obj, role, fields, parts)
    except ValueError as exc:
        return dict(status='rejected', reason=str(exc))
    original = violations(sc, graph)
    use = sc
    if original:
        if (role not in patched or len(parts) < 2 or
                any(v['component'] != 'MaxCountConstraintComponent' for v in original)):
            return dict(status='shape_review', violations=original)
        use = patched[role]
        if violations(use, graph):
            return dict(status='shape_review', violations=original)
        compile_function(use, fn)
    param, = fn['parameters']
    result = run_function(fn, {param['name']: subject['raw_text']}, use, enrich(use, graph), prepared=True)
    ids = {e['id'] for e in graph['object_facts'] if e['predicate'] == role}
    ok = (set(result['value']) == {v for v, _ in parts} and len(ids) == len(parts)
          and ids.issubset(result['fact_ids']))
    return dict(status='verified' if ok else 'mismatch', original=original, values=result['value'],
                evidence=result['fact_ids'], graph=graph, schema_sha256=digest(use))


def experiment(batch, index, plans, sc, tools, approved, patched):
    samples, calls, venues = {}, [], []
    for group, src in batch:
        if group == 'national':
            continue
        cells, pages = unpack(src)
        for task, cols, mode in projections(index, plans, src, cells[0]):
            role, fields = ROLES[task]
            for i, row in cells.items():
                if not i or any(cols[k] not in row for k in fields):
                    continue
                subject, obj = (row[cols[k]] for k in fields)
                if mode == 'bound' and task == 'ground':
                    venue = linked(obj, pages)
                    if venue and not needs_review(obj):
                        venues.append((src, row, obj, venue, cells[0]))
                hard = task != 'captain' and needs_review(obj)
                if mode == 'bound' and not hard:
                    continue
                if mode == 'bound' and group == 'development' and hard:
                    samples.setdefault(obj['raw_text'], (obj, role))
                entry = dict(group=group, task=task, mode=mode, subject=subject['id'], target=obj['id'])
                calls.append(entry)
                if mode != 'bound' and subject['id'] not in approved:
                    entry['status'] = 'no_club_evidence'
                    continue
                if mode == 'venue_view':
                    venue = linked(obj, pages)
                    if not venue or not VENUE.search(venue['text'].split(' . ', 1)[0][:350]):
                        entry['status'] = 'no_venue_evidence'
                        continue
                parts = segments(obj, role)
                entry['parts'] = parts
                if not parts or needs_review(subject) or not subject['raw_text'].strip():
                    entry['status'] = 'review'
                    continue
                entry.update(check_function(sc, tools[task], src, subject, obj, role, fields, parts, patched))
    return samples, calls, venues


# Named stress cases reviewed on the article snippets. Used only after extraction.
EVENT_CHECKS = {
    'Seoul_World_Cup_Stadium': {(2014, 66704)},
    'Khao_Plong_Stadium': {(2011, 5574)},
    'Tuanku_Abdul_Rahman_Stadium': {(2004, 45000)},
    **{k: set() for k in ('Steelyard_Stadium', 'Surakul_Stadium', 'Tan_Sri_Dato_Hj_Hassan_Yunos_Stadium',
                          'Petaling_Jaya_Stadium', 'Tunas_Bangsa_Stadium', 'Todoroki_Athletics_Stadium',
                          'Hitachi_Kashiwa_Soccer_Stadium', 'IAI_Stadium_Nihondaira', 'Tosu_Stadium',
                          'Yamanashi_Chuo_Bank_Stadium', 'Lerkendal_Stadion')},
}


def temporal(venues, out):
    graph = Graph()
    graph.bind('f', NS)
    pages, expected, events, links = {}, [], set(), {}
    comparisons = Counter()
    for src, row, obj, page, headers in venues:
        wiki = page['wiki_id']
        pages[wiki] = page['text']
        material = source_material(src)
        for hit in dated(page['text']):
            observe(graph, wiki, page['id'], material=material, **hit)
            events.add((wiki, hit['year'], hit['kind'], hit['value']))
        raw = mentions(page['text'])
        for hit in raw:
            if re.search(SIZE, hit['quote']):
                observe(graph, wiki, page['id'], 'undated', hit['value'], hit['quote'],
                        hit['span'][0], material)
        years = re.findall(YEAR, src['table']['title'])
        j = column(headers, {'capacity', 'stadium capacity'})
        links[obj['id']] = (wiki, page['id'], j in row and bool(re.fullmatch(SIZE, row[j]['raw_text'])))
        if len(years) != 1 or j not in row or not re.fullmatch(SIZE, row[j]['raw_text']):
            continue
        cap = row[j]
        year, value = int(years[0]), int(cap['raw_text'].replace(',', ''))
        observe(graph, wiki, cap['id'], 'table', value, cap['raw_text'], 0, material,
                year=year, scope=src['context_id'])
        expected.append((wiki, year, src['context_id'], value, cap['id']))
        numbers = {h['value'] for h in raw}
        if numbers:
            comparisons['agree' if numbers == {value} else 'different' if value not in numbers else 'mixed'] += 1
    graph.serialize(out/'observations.ttl', format='turtle')
    persisted = Graph().parse(out/'observations.ttl')
    candidates = []
    for cell, (wiki, sid, has_capacity) in links.items():
        hits = passage_candidates(persisted, wiki, sid)
        candidates.append(dict(cell=cell, passage=sid, wiki=wiki, usable_table_amount=has_capacity,
                               candidates=hits))
    write(out/'passages.json', candidates)
    for wiki, year, kind, number in events:
        if number not in lookup(persisted, wiki, year, kind)['sources']:
            raise ValueError('Lost event evidence')
    checks = []
    for wiki, year, scope, expected_value, cell in expected:
        result = lookup(persisted, wiki, year, 'table', scope)
        if result['status'] == 'found' and (result['value'] != expected_value or
                                            cell not in result['sources'][expected_value]):
            raise ValueError('Table projection changed')
        checks.append(dict(wiki=wiki, year=year, scope=scope, cell=cell, table=result,
                           text=lookup(persisted, wiki, year, 'reported'),
                           change=lookup(persisted, wiki, year, 'change')))
    metrics, audit = defaultdict(Counter), []
    for key, truth in EVENT_CHECKS.items():
        text = pages['/wiki/'+key]
        for method in ('nearest', 'explicit'):
            hits = dated(text, method == 'nearest')
            predicted = {(h['year'], h['value']) for h in hits}
            metrics[method].update(tp=len(predicted & truth), fp=len(predicted - truth),
                                   fn=len(truth - predicted), exact=int(predicted == truth))
            audit.append(dict(wiki=key, method=method, hits=hits, expected=sorted(truth)))
    write(out/'time_checks.json', dict(cases=audit, queries=checks, events=sorted(events)))
    return dict(pages=len(pages), observations=len(set(persisted.subjects(RDF.type, NS.Capacity))),
                missing_table=Counter('candidate' if r['candidates'] else 'none' for r in candidates
                                      if not r['usable_table_amount']),
                table_calls=Counter(r['table']['status'] for r in checks), comparisons=comparisons,
                same_year_reported=Counter(r['text']['status'] for r in checks),
                events=len(events), challenge_pages=len(EVENT_CHECKS), challenge=metrics)


def regression(train, sc, library, patched):
    """Re-execute saved arguments on both schema versions with freshly materialized graphs."""
    result = defaultdict(Counter)
    functions = {f['id']: f for f in library}
    graphs = {}
    for n in range(1, 36):
        folder = train/'questions'/f'{n:03d}'
        graph = explicit_graph(read(folder/'graph_adopted.json'))
        graphs[n] = graph
        for probe in read(folder/'new_probes.json'):
            fn = functions[probe['function_id']]
            for role, alternative in patched.items():
                if role not in fn['schema_dependencies']:
                    continue
                if explicit_graph(probe['graph']) != graph:
                    raise ValueError('Mismatched replay source')
                a, b = [execute(s, fn, enrich(s, graph), probe['arguments']) for s in (sc, alternative)]
                result[fn['id']]['changed' if a != b else a['status']] += 1
    alternatives = {}
    baseline = {n: dict(graph=enrich(sc, graph)) for n, graph in graphs.items()}
    for role, variant in patched.items():
        changed = {n: dict(graph=enrich(variant, graph)) for n, graph in graphs.items()}
        for fid, fn in functions.items():
            if role in fn['schema_dependencies'] and not result.get(fid, {}).get('ok'):
                alternatives[fid] = fill_gap(fid, sc, library, baseline, variant, library, changed, limit=60)
    return dict(saved=result, generated=alternatives)


def run(train, output):
    manifest, sources = training_sources(train)
    if manifest['indices'] != list(range(1, 36)) or any(
            output.resolve().is_relative_to(p.resolve()) for p in (train, PREPARED, HYBRIDQA_ROOT)):
        raise ValueError('Expected the original training chain and a separate output')
    output.mkdir(parents=True, exist_ok=False)
    sc, index, _, tools = build(train, manifest['indices'], sources)
    library = read(train/'questions/035/functions_adopted.json')
    tools['ground'] = next(f for f in library if f['id'] == 'get_club_home_ground')
    plans = {task: compile_function(sc, fn) for task, fn in tools.items()}
    patched = {k: relaxed(sc, k) for k in ('homeGround', 'teamShirtSponsor')}
    batch = list(inputs())
    seen = {}
    excluded = {r['page_key'] for part in read(PREPARED/'selection_manifest.json')['splits'].values()
                for r in part['selection']}
    for group, src in batch:
        page = page_key(src['table'])
        if page in excluded or page in index.pages or seen.setdefault(page, group) != group:
            raise ValueError('Main page overlap')
    approved, types = roles(batch, output)
    print('Type check', types, flush=True)
    samples, calls, venues = experiment(batch, index, plans, sc, tools, approved, patched)
    write(output/'calls.json', calls)
    multi, audit = score_segments(samples)
    write(output/'segments.json', audit)
    counts, migrated = defaultdict(Counter), Counter()
    for r in calls:
        counts['/'.join([r['group'], r['mode'], r['task']])][r['status']] += 1
        if r['status'] == 'verified' and r['original']:
            migrated[r['task']] += 1
    print('Multi-value check', multi, counts, flush=True)
    result = dict(tables=Counter(k for k, _ in batch), pages=Counter(seen.values()),
                  versions={k: version(k) for k in ('pyshacl', 'csvw', 'rdflib')},
                  schema=digest(sc), scoped_schema={k: digest(s) for k, s in patched.items()},
                  affected={k: [f['id'] for f in library if k in f['schema_dependencies']] for k in patched},
                  regression=regression(train, sc, library, patched),
                  roles=types, multi=multi, calls=counts, accepted_after_relaxation=migrated,
                  temporal=temporal(venues, output))
    write(output/'summary.json', result)
    print(result['temporal'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output)
