"""Split source-backed venue identities and compare graph, key and function behavior."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from audit_domain_kernel_v6 import training_sources
from study_linkml_v6 import PREPARED, read, write
from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
from fibo_hybridqa.dependency_replay_v6 import Replay, explicit_graph, validate_program
from fibo_hybridqa.domain_graph_v6 import validate_shapes
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.graph_identity_v6 import canonicalize_fact_ids, normalize_graph_ids
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.identity_migration_v6 import (
    Anchors, KEY, LINKED, extend_schema, material, migrate, page_reference, proposals, resolve_name,
    resolve_page, scoped_function,
)
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.schema_policy_v6 import check_schema
from fibo_hybridqa.sequential_schema_v4 import digest

COACH = 'get_coach_by_club_home_ground'
FORMER = 'get_coach_former_club_by_home_ground_and_country'

# Evaluation only. Manually inspected rows in the 2008 Kazakhstan table. Row 2 is unlinked.
MANAGER_ROWS = {'/wiki/Central_Stadium_(Aktobe)': [1], '/wiki/Central_Stadium_(Almaty)': [2,8,10],
                '/wiki/Kazhymukan_Munaitpasov_Stadium_(Astana)': [3],
                '/wiki/Kazhymukan_Munaitpasov_Stadium_(Shymkent)': [12]}


def archive(train):
    manifest, sources = training_sources(train)
    if manifest['indices'] != list(range(1,36)):
        raise ValueError('Use the 35-round archive')
    contexts = {}
    for n in manifest['indices']:
        folder = train/'questions'/f'{n:03d}'
        schema = read(folder/'schema_adopted.json')
        library = read(folder/'functions_adopted.json')
        raw = read(folder/'graph_adopted.json')
        receipt = read(folder/'result.json')
        graph = explicit_graph(raw)
        calls = read(folder/'new_probes.json')
        if (raw['schema_sha256']!=digest(schema) or raw['context_id']!=receipt['context_id']
                or receipt.get('new_probes_sha256',digest(calls))!=digest(calls)
                or any(explicit_graph(c['graph'])!=graph for c in calls)):
            raise ValueError('Changed input archive')
        contexts[n] = (sources[raw['context_id']], graph,
                       [{k:p[k] for k in ('function_id','arguments')} for p in calls])
    return schema, library, contexts


def verify_migration(sc, trial, src, before, after, record):
    if record['review']:
        raise ValueError('Unassigned facts must be reviewed before replay')
    def facts(g):
        return {f['id']:f for k in ('object_facts','data_facts') for f in g[k]}
    previous, current = facts(before), facts(after)
    touched = {k for k,f in previous.items() if any(f.get(p) in record['mapping'] for p in ('subject','object'))}
    lineage = record['lineage']
    if {r['before'] for r in lineage}!=touched or any(previous[k]!=current.get(k) for k in previous.keys()-touched):
        raise ValueError('Migration lost assertions or changed an unrelated fact')
    for old in touched:
        refs = [digest(ref) for r in lineage if r['before']==old for ref in current[r['after']]['evidence']]
        if sorted(refs)!=sorted(digest(ref) for ref in previous[old]['evidence']):
            raise ValueError('Migration lost or duplicated a citation')
    def shapes(s, g):
        return validate_shapes(s,enrich(s,g))['violations']
    a,b = shapes(sc,before), shapes(trial,after)
    if any(v not in a for v in b) or any(v['entity'] in record['mapping'] for v in b):
        raise ValueError('Unexpected shape regression')
    # Check the ambiguity left by the original name key even after a correct edge partition.
    baseline = deepcopy(after)
    baseline['data_facts'] = [f for f in baseline['data_facts'] if f['predicate']!=KEY]
    for e in baseline['entities']:
        if e['class_id']==LINKED:
            e['class_id']='Stadium'
    new_ids = {v for part in record['mapping'].values() for v in part.values()}
    name_duplicates = [i for i in binding_issues(sc,baseline)
                       if new_ids.intersection(i.get('entities',[]))]
    # Distinguish article observations from the capacity reported by the table.
    anchors, pairs = Anchors(src), []
    for r in lineage:
        if r['predicate']!='stadiumCapacity':
            continue
        page = next(p for p in anchors.pages.values() if p['wiki_id']==r['wiki'])
        f = current[r['after']]
        for cell in anchors.verified_cells(page, anchors.venue):
            cap = anchors.rows[cell['row']].get(anchors.capacity)
            if not cap or not cap['raw_text'].replace(',','').isdigit():
                continue
            pairs.append(dict(cell=cap['id'], source='text' if r['methods']==['venue_passage'] else 'table',
                              wiki=r['wiki'], table=cap['raw_text'], value=f['value'],
                              agree=cap['raw_text'].replace(',','')==f['value']))
    record.update(touched=len(touched), old_key_duplicates=len(name_duplicates), capacity=pairs,
                  shape_before=Counter(v['constraint'] for v in a), shape_after=Counter(v['constraint'] for v in b),
                  key_before=binding_issues(sc,before), key_after=binding_issues(trial,after))


def replay(sc, trial, library, contexts, updates):
    base = {n:(g,calls) for n,(_,g,calls) in contexts.items()}
    new = {n:(updates.get(n,g),calls) for n,(_,g,calls) in contexts.items()}
    engine, oracle = Replay(), Replay()
    engine.advance(sc,library,base,full=True)
    old = engine.fingerprints()[1]
    changes = engine.advance(trial,library,new)
    oracle.advance(trial,library,new,full=True)
    if engine.fingerprints()!=oracle.fingerprints():
        raise ValueError('Selective replay disagrees with full computation')
    results = oracle.fingerprints()[1]
    return dict(calls=len(old), changed=[k for k in old if old[k]!=results[k]],
                values_changed=[k for k in old if old[k].get('value')!=results[k].get('value')],
                status=Counter(r['status'] for r in results.values()), full_equality=True,
                rebuilt=len(changes['builds']), executed=len(changes['events']), affected=changes['affected'])


def venue_queries(fn, sc, trial, before, after, record):
    facts = {f['id']:f for f in after['object_facts']}
    old, new = enrich(sc,before), enrich(trial,after)
    rows = []
    for r in record['lineage']:
        if r['predicate']!='homeGround':
            continue
        club = facts[r['after']]['subject']
        name, = [f['value'] for f in after['data_facts'] if f['subject']==club and f['predicate']=='clubName']
        expected, = [f for f in after['data_facts'] if f['subject']==r['child'] and f['predicate']=='stadiumName']
        a,b = [run_function(fn,{'club_name':name},s,g,prepared=True) for s,g in [(sc,old),(trial,new)]]
        ok = b['value']==[expected['value']] and {r['after'],expected['id']}.issubset(b['fact_ids'])
        rows.append(dict(club=name, before=a['value'], after=b['value'], verified=ok,
                         wiki=r['wiki'], evidence=b['fact_ids']))
    return rows


def add_managers(sc, graph, src):
    """Controlled view of the Manager column, applied identically to both arms."""
    a = Anchors(src)
    col = a.column({'manager'})
    if col is None:
        raise ValueError('Missing Manager column')
    title, = [p for p in src['paragraphs'] if p.get('source_uid')=='title']
    league, = [e['id'] for e in graph['entities'] if e['class_id']=='Competition']
    patch = dict(entities=[], object_facts=[], data_facts=[], issues=[])
    def node(key, cls, label, refs):
        patch['entities'].append(dict(id=key, class_id=cls, label=label, evidence=refs))
    def edge(u, pred, v, refs):
        patch['object_facts'].append(dict(id='obj'+str(len(patch['object_facts'])), subject=u,
                                          predicate=pred, object=v, evidence=refs))
    def value(u, pred, text, refs):
        patch['data_facts'].append(dict(id='lit'+str(len(patch['data_facts'])), subject=u,
                                        predicate=pred, value=text, unit=None, evidence=refs))
    tr = [dict(source_id=title['id'],quote=title['text'])]
    node('edition','TournamentEdition',title['text'],tr)
    value('edition','editionSeasonLabel',title['text'],tr)
    edge('edition','editionOfCompetition',league,tr)
    for fact in graph['object_facts']:
        if fact['predicate']!='homeGround':
            continue
        venue, = [a.cells[ref['source_id']] for ref in fact['evidence']]
        i = venue['row']
        team, manager = a.rows[i][a.team], a.rows[i][col]
        if not manager['raw_text'].strip() or len(manager['links'])>1:
            continue
        who, tenure = 'who'+str(i), 'job'+str(i)
        mr = [dict(source_id=manager['id'], quote=manager['raw_text'])]
        cr = [dict(source_id=team['id'], quote=team['raw_text'])]
        node(who,'Coach',manager['raw_text'],mr)
        value(who,'coachName',manager['raw_text'],mr)
        node(tenure,'ClubHeadCoachTenure',tenure,cr+mr+tr)
        edge(tenure,'tenureClub',fact['subject'],cr)
        edge(tenure,'tenureCoach',who,mr)
        edge(tenure,'tenureEdition','edition',tr)
    # Build a disposable combined probe view. The archived graph is never edited.
    combined = dict(graph, issues=[])
    for group in ('entities','data_facts','object_facts'):
        combined[group] = graph[group]+patch[group]
    candidate,audit = normalize_graph_ids(combined,sc,src['context_id'])
    if audit['quarantined_references'] or audit['schema_boundary_omissions']:
        raise ValueError('Could not attach tenure probe')
    canonicalize_fact_ids(candidate,src['context_id'])
    checked = check_graph(candidate,sc,material(src))
    if any(v not in validate_shapes(sc,enrich(sc,graph))['violations']
           for v in validate_shapes(sc,enrich(sc,checked))['violations']):
        raise ValueError('Tenure probe broke a shape')
    return checked


def coaches(fn, sc, trial, src, before, after, record):
    scoped = scoped_function(fn)
    validate_program(scoped,trial)
    left = add_managers(sc, before, src)
    right = add_managers(trial, after, src)
    a = Anchors(src)
    manager = a.column({'manager'})
    output = []
    for old, parts in record['mapping'].items():
        old_name, = [f['value'] for f in left['data_facts'] if f['subject']==old and f['predicate']=='stadiumName']
        for wiki, child in parts.items():
            if resolve_page(trial,src,after,record,wiki)!=child:
                raise ValueError('Mismatched page mapping')
            label, = [f['value'] for f in right['data_facts'] if f['subject']==child and f['predicate']=='stadiumName']
            original = run_function(fn,{'stadium_name':old_name},sc,left)
            by_name = run_function(fn,{'stadium_name':label},trial,right)
            by_page = run_function(scoped,{'stadium_page':wiki},trial,right)
            expected = sorted(a.rows[j][manager]['raw_text'] for j in MANAGER_ROWS[wiki])
            cited = {ev['source_id'] for f in right['data_facts'] if f['predicate']=='coachName'
                     and f['id'] in by_page['fact_ids'] for ev in f['evidence']}
            if cited != {a.rows[j][manager]['id'] for j in MANAGER_ROWS[wiki]}:
                raise ValueError('Manager answer lacks exact source rows')
            output.append(dict(wiki=wiki, expected=expected, old=original['value'],
                               name=by_name['value'], page=by_page['value'], evidence=by_page['fact_ids']))
    if {r['wiki'] for r in output}!=set(MANAGER_ROWS):
        raise ValueError('Reassess the manager challenge')
    return output


def former_control(sc, fn):
    """Fictional two-venue control. No synthetic assertions enter any historical graph."""
    scoped = scoped_function(fn)
    validate_program(scoped,sc)
    g = dict(entities=[], data_facts=[], object_facts=[], issues=[])
    proof = {}
    def add(group, item, text):
        sid = 'synthetic:'+item['id']
        proof[sid] = text
        g[group].append(dict(item, evidence=[dict(source_id=sid,quote=text)]))
    for code in ('A','B'):
        for key,cls,value in [('v',LINKED,'Park'),('c','Club','Home '+code),
                              ('t','ClubHeadCoachTenure','Tenure '+code),('h','Coach','Coach '+code),
                              ('f','Club','Former '+code),('s','TournamentEdition','Season '+code),
                              ('l','Competition','League '+code)]:
            add('entities',dict(id=key+code,class_id=cls,label=value),value)
        for key,pred,v in [('v',KEY,'/wiki/Park_'+code),('v','stadiumName','Park'),
                           ('c','clubName','Home '+code),('h','coachName','Coach '+code),
                           ('f','clubName','Former '+code),('f','clubCountry','Exampleland'),
                           ('s','editionSeasonLabel','Season '+code),('l','competitionName','League '+code)]:
            add('data_facts',dict(id='d'+str(len(g['data_facts'])),subject=key+code,predicate=pred,
                                  value=v,unit=None),v)
        for a,pred,b in [('c','homeGround','v'),('t','tenureClub','c'),('t','tenureEdition','s'),
                         ('s','editionOfCompetition','l'),('t','tenureCoach','h'),('h','coachFormerClub','f')]:
            add('object_facts',dict(id='o'+str(len(g['object_facts'])),subject=a+code,
                                    predicate=pred,object=b+code),a+code+' '+pred+' '+b+code)
    g = check_graph(g,sc,proof)
    if binding_issues(sc,g) or validate_shapes(sc,enrich(sc,g))['violations']:
        raise ValueError('Malformed synthetic control')
    def call(tool, **args):
        return sorted(run_function(tool,args,sc,g)['value'])
    controls = dict(name=call(fn,stadium_name='Park',former_club_country='Exampleland'),
                    wrong_country=call(scoped,stadium_page='/wiki/Park_A',former_club_country='Elsewhere'),
                    wrong_page=call(scoped,stadium_page='/wiki/Other',former_club_country='Exampleland'))
    for code in ('A','B'):
        controls[code] = call(scoped,stadium_page='/wiki/Park_'+code,former_club_country='Exampleland')
    if controls!=dict(name=['Former A','Former B'], A=['Former A'], B=['Former B'],
                      wrong_country=[], wrong_page=[]):
        raise ValueError('Unexpected former-club result: '+str(controls))
    return controls


def withdrawal(sc, src, original, updated, record):
    """Test both stale decisions and fresh reconstruction after removing each backlink."""
    counts = Counter()
    for old, part in record['mapping'].items():
        for wiki in part:
            copy = deepcopy(src)
            page, = [p for p in copy['paragraphs'] if p.get('wiki_id')==wiki]
            page['linked_cells'] = []
            try:
                resolve_page(sc,copy,updated,record,wiki)
            except ValueError:
                counts['stale_rejected'] += 1
            else:
                raise ValueError('Stale migration was accepted')
            if old in proposals(original, Anchors(copy)):
                raise ValueError('Withdrawn evidence still valid')
            counts['fresh_blocked'] += 1
            counts['withdrawals'] += 1
    return counts


def name_controls(sc, src, graph, record):
    anchors = Anchors(src)
    cases = []
    for group in record['mapping'].values():
        for wiki, child in group.items():
            name, = [f['value'] for f in graph['data_facts']
                     if f['subject']==child and f['predicate']=='stadiumName']
            city, = [f['object'] for f in graph['object_facts']
                     if f['subject']==child and f['predicate']=='stadiumCity']
            label, = [f['value'] for f in graph['data_facts']
                      if f['subject']==city and f['predicate']=='cityName']
            page, = [p for p in anchors.pages.values() if p['wiki_id']==wiki]
            locations = {anchors.rows[c['row']][anchors.location]['raw_text']
                         for c in anchors.verified_cells(page,anchors.venue)}
            if len(locations)!=1:
                raise ValueError('Multiple candidate locations')
            raw = locations.pop()
            result = dict(name=name, wiki=wiki, label=label, raw=raw)
            for method, value in [('name_only',None),('city_key',label),('location_cell',raw),
                                  ('linked_alias',raw)]:
                answer = resolve_name(sc,src,graph,record,name,value,aliases=method=='linked_alias')
                if answer['status']=='resolved' and answer['stadium_page']!=wiki:
                    raise ValueError('Wrong city disambiguation')
                result[method] = answer['status']
            cases.append(result)
    return cases


def run(train, out):
    if any(out.resolve().is_relative_to(p.resolve()) for p in (train,PREPARED,HYBRIDQA_ROOT)):
        raise ValueError('Use a fresh output separate from the source')
    out.mkdir(parents=True,exist_ok=False)
    sc, library, contexts = archive(train)
    fns = {f['id']:f for f in library}
    all_material, selected, refs = {}, {}, []
    stadiums = Counter()
    for n,(src,g,_) in contexts.items():
        all_material.update(material(src))
        groups = proposals(g,Anchors(src))
        if groups:
            selected[n] = groups
            refs.extend(page_reference(p) for parts in groups.values() for p in parts.values())
        count = Counter(f['subject'] for f in g['object_facts'] if f['predicate']=='stadiumCity')
        for node in g['entities']:
            if node['class_id']=='Stadium':
                stadiums[count[node['id']]] += 1
    trial = extend_schema(sc,refs)
    check_schema(trial,all_material)
    write(out/'schema.json',trial)
    variants = [scoped_function(f) for f in library if any(p['name']=='stadium_name' for p in f['parameters'])]
    for fn in variants:
        validate_program(fn,trial)
    write(out/'scoped_functions.json',variants)
    control = former_control(trial,fns[FORMER])
    withdrawals = Counter()
    lookups = []
    updates, records, queries = {}, {}, []
    for n in selected:
        src,g,_ = contexts[n]
        _, strict = migrate(trial,g,src,bridges=False)
        updated, record = migrate(trial,g,src)
        record['direct_review'] = strict['review']
        verify_migration(sc,trial,src,g,updated,record)
        withdrawals.update(withdrawal(trial,src,g,updated,record))
        lookups.extend(name_controls(trial,src,updated,record))
        queries.extend(venue_queries(fns['get_club_home_ground'],sc,trial,g,updated,record))
        updates[n], records[n] = updated,record
        write(out/f'graph_{n:03d}.json',updated)
    write(out/'lineage.json',records)
    write(out/'venues.json',queries)
    write(out/'name_queries.json',lookups)
    print('Views',list(selected),'verified calls',sum(r['verified'] for r in queries),flush=True)
    src,g,_ = contexts[11]
    coach = coaches(fns[COACH],sc,trial,src,g,updates[11],records[11])
    write(out/'coaches.json',coach)
    result = replay(sc,trial,library,contexts,updates)
    write(out/'replay.json',result)
    records = list(records.values())
    moves = [m for r in records for m in r['lineage']]
    summary = dict(schema=digest(trial), city_counts=stadiums, synthetic_former=control, withdrawals=withdrawals,
        lookups={k:Counter(r[k] for r in lookups) for k in ('name_only','city_key','location_cell','linked_alias')},
        originals=sum(len(r['mapping']) for r in records),
        children=sum(len(part) for r in records for part in r['mapping'].values()),
        moved=sum(r['touched'] for r in records), output=Counter(m['predicate'] for m in moves),
        unit_rebound=sum(m['unit_rebound'] for m in moves), spelling=sum(m['changed_value'] for m in moves),
        methods=Counter(k for m in moves for k in m['methods']),
        direct_review=sum(len(r['direct_review']) for r in records),
        name_key_duplicates=sum(r['old_key_duplicates'] for r in records),
        capacity=Counter((x['source']+'_agree' if x['agree'] else x['source']+'_different')
                         for r in records for x in r['capacity']),
        home_calls=len(queries), home_verified=sum(q['verified'] for q in queries),
        coaches={k:sum(sorted(q[k])==q['expected'] for q in coach) for k in ('old','name','page')},
        replay={k:v for k,v in result.items() if k!='affected'})
    write(out/'summary.json',summary)
    print(summary)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
