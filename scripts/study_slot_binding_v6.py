"""Check automatic column binding on unseen football tables and a chronological challenge."""
import argparse
from collections import Counter
from pathlib import Path
import re

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import PREPARED, read, sha
from replay_schema_impact_v6 import captain_function
from study_linkml_v6 import LEAGUE as PREVIOUS_LEAGUE, write
from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.hybridqa_data import adapt_source, page_key
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.sequential_schema_v4 import digest
from fibo_hybridqa.slot_binding_v6 import ColumnIndex, function_plans, narrower, table_graph
from fibo_hybridqa.spires_v6 import compile_function, compile_projection, candidate_graph


LEAGUE = re.compile(
    r"^\d{4}_(?:League_of_Ireland|Major_League_Soccer_season|North_American_Soccer_League_season|"
    r"Malaysia_(?:Premier|FAM)_League|United_Football_League_\(Philippines\)|Cambodian_League|"
    r"Myanmar_National_League|Thai_Division_[12]_League(?:_\w+)?|Indonesia(?:n_Premier|_Super)_League|"
    r"Uzbek_League|J\._League_Division_1|K_League(?:_Challenge)?|Tippeligaen|Dhivehi_League|"
    r"V\.League_[12]|National_Women's_Soccer_League_season)_\d+$")
MODES = ('history','schema','role')


def cohort():
    data = HYBRIDQA_ROOT/'WikiTables-WithLinks'
    selection = read(PREPARED/'selection_manifest.json')
    excluded = {r['page_key'] for part in selection['splits'].values() for r in part['selection']}
    paths = sorted((data/'tables_tok').glob('*.json'))
    excluded.update(page_key(read(p)) for p in paths if PREVIOUS_LEAGUE.fullmatch(p.stem))
    for path in paths:
        if not LEAGUE.fullmatch(path.stem):
            continue
        t = read(path)
        if page_key(t) not in excluded:
            linked = data/'request_tok'/path.name
            yield adapt_source(t,read(linked),'binding_audit'),dict(table=sha(path),linked=sha(linked))


def build(train,indices,sources):
    examples = []
    for n in indices:
        folder = train/'questions'/f'{n:03d}'
        graph = read(folder/'graph_adopted.json')
        sc = read(folder/'schema_adopted.json')
        if graph['schema_sha256']!=digest(sc):
            raise ValueError('Wrong graph schema')
        examples.append((sources[graph['context_id']],graph))
    library = {fn['id']:fn for fn in read(folder/'functions_adopted.json')}
    sponsor = library['get_shirt_sponsor_by_team']
    tools = {'sponsor':sponsor,'captain':captain_function(sponsor,sc)}
    plans = {k:compile_function(sc,fn) for k,fn in tools.items()}
    plans['ground'] = compile_projection(sc,'Club',['homeGround','stadiumCapacity'])
    return sc,ColumnIndex(sc,examples),plans,tools


def reference(task,source):
    """Evaluation convention only. General sponsorship and kit supply do not specify shirt sponsors."""
    cols = {'teamLabel':{'team','club'}}
    if task=='sponsor':
        cols['sponsorName'] = {'shirt sponsor'}
    elif task=='captain':
        cols['personName'] = {'captain','team captain'}
    else:
        cols = dict(clubName={'club','club name','team'},
                    stadiumName={'stadium','home stadium','home venue','ground','venue','arena'},
                    stadiumCapacity={'capacity','stadium capacity'})
    expected = {}
    for key,names in cols.items():
        matches = [c['column'] for c in source['table']['cells'] if c['row']==0
                   and c['raw_text'].strip().casefold() in names]
        if len(matches)!=1:
            return None
        expected[key] = matches[0]
    return expected


def score(expected,decision):
    if decision['status']!='bound':
        return 'miss' if expected else 'reject'
    if not expected:
        return 'false_plan'
    return 'match' if decision['columns']==expected else 'wrong_column'


def verify(sc,index,plan,source,decision,task,tool,parts,skip=()):
    rows = []
    for item in index.fill_rows(plan,decision,source,{'stadiumCapacity':'people'}):
        if item['row'] in skip:
            continue
        record = {'row':item['row'],'status':item['status']}
        rows.append(record)
        if item['status']!='candidate':
            continue
        try:
            graph = candidate_graph(sc,plan,source,item['bindings'],item['candidate'])
        except (ValueError,ArithmeticError) as exc:
            record.update(status='graph_review',reason=str(exc)[:140])
            continue
        record.update(status='graph_verified',graph_sha256=digest(graph))
        parts.append(graph)
        if tool:
            args = {'team_label':item['bindings']['teamLabel']['quote']}
            role,key = ('teamCaptain','personName') if task=='captain' else ('teamShirtSponsor','sponsorName')
            ids = {e['id'] for e in graph['object_facts'] if e['predicate']==role}
            result = run_function(tool,args,sc,enrich(sc,graph),prepared=True)
            ok = result['value']==[item['bindings'][key]['quote']] and bool(ids.intersection(result['fact_ids']))
            record['status'] = 'tool_verified' if ok else 'tool_review'
    return rows


def check_table(sc,source,parts,tools,decisions,rows,ground_fn,ground_decision):
    if not parts:
        return {'status':'no_parts'},None
    try:
        graph = table_graph(sc,source,parts)
    except (ValueError,ArithmeticError) as exc:
        return dict(status='review',reason=str(exc)[:120]),None
    cells = {(c['row'],c['column']):c for c in source['table']['cells']}
    ready = enrich(sc,graph)
    results = Counter()
    for item in rows:
        task = item['task']
        if task in ('ground','ground_only') and item['status']=='graph_verified':
            cols = (ground_decision if task=='ground_only' else decisions[task]['methods']['role'])['columns']
            club = cells[item['row'],cols['clubName']]
            venue = cells[item['row'],cols['stadiumName']]
            param, = ground_fn['parameters']
            call = run_function(ground_fn,{param['name']:club['raw_text']},sc,ready,prepared=True)
            facts = {f['id'] for f in graph['object_facts'] if f['predicate']=='homeGround' and
                     any(r['source_id']==venue['id'] for r in f['evidence'])}
            status = ('supported' if call['value']==[venue['raw_text']] and
                      facts.intersection(call['fact_ids']) else 'mismatch')
            item['table_call'] = status
            results[status] += 1
            continue
        if task not in tools or item['status'] not in ('tool_verified','missing_value'):
            continue
        cols = decisions[task]['methods']['role']['columns']
        role,field = ('teamCaptain','personName') if task=='captain' else ('teamShirtSponsor','sponsorName')
        name = cells[item['row'],cols['teamLabel']]['raw_text']
        cell = cells.get((item['row'],cols[field]))
        if not name.strip() or not cell:
            continue
        blank = item['status']=='missing_value'
        if blank and cell['raw_text'].strip():
            continue
        answer = run_function(tools[task],{'team_label':name},sc,ready,prepared=True)
        facts = {f['id'] for f in ready['object_facts'] if f['predicate']==role and
                 any(r['source_id']==cell['id'] for r in f['evidence'])}
        if blank:
            status = 'empty' if answer['value']==[] else 'spurious'
        else:
            status = ('supported' if answer['value']==[cell['raw_text']] and
                      facts.intersection(answer['fact_ids']) else 'mismatch')
        item['table_call'] = status
        results[status] += 1
    if results['mismatch'] or results['spurious']:
        return dict(status='review',calls=results),None
    return dict(status='verified',calls=results),graph


def challenge(train,indices,sources):
    sc,index,plans,tools = build(train,indices[:-1],sources)
    old = read(train/'questions'/f'{indices[-1]:03d}'/'graph_adopted.json')
    source = sources[old['context_id']]
    plan = plans['sponsor']
    decision = index.bind(plan,source)
    return dict(origin=indices[-1],last_training=indices[-2],decision=decision,
                conflicts=index.conflicts(plan,source,old),
                rows=verify(sc,index,plan,source,decision,'sponsor',tools['sponsor'],[]))


def run(train,output):
    manifest,sources = training_sources(train)
    indices = manifest['indices']
    if indices!=list(range(1,36)) or any(output.resolve().is_relative_to(p.resolve())
                                          for p in (train,PREPARED,HYBRIDQA_ROOT)):
        raise ValueError('Use the 35-round training chain and a fresh separate output')
    output.mkdir(parents=True,exist_ok=False)
    (output/'graphs').mkdir()
    write(output/'challenge.json',challenge(train,indices,sources))
    sc,index,plans,tools = build(train,indices,sources)
    library = read(train/'questions'/'035'/'functions_adopted.json')
    all_plans,rejected = function_plans(sc,library)
    (fid_short,short), = narrower(plans['ground'],all_plans).items()
    ground_fn = next(f for f in library if f['id']==fid_short)
    matches = {fid:Counter() for fid in all_plans}
    report, observations, pages = [], [], set()
    counts = {task:{mode:Counter() for mode in MODES} for task in plans}
    support = {task:{pid:dict(role=via,labels={m:sorted(index.labels(pid,via,m)) for m in MODES})
                     for pid,via in index.leaves(plan).items()} for task,plan in plans.items()}
    write(output/'labels.json',support)
    for i,(source,hashes) in enumerate(cohort(),1):
        pages.add(page_key(source['table']))
        table = dict(context_id=source['context_id'],inputs=hashes,decisions={},functions={})
        report.append(table)
        for fid,plan in all_plans.items():
            decision = index.bind(plan,source)
            matches[fid][decision['status']] += 1
            if decision['status'] not in ('missing','ambiguous','collision'):
                table['functions'][fid] = decision
        parts,local = [],[]
        for task,plan in plans.items():
            decisions = {m:index.bind(plan,source,m) for m in MODES}
            expected = reference(task,source)
            table['decisions'][task] = {'methods':decisions,'reference':expected}
            for mode,decision in decisions.items():
                counts[task][mode][score(expected,decision)] += 1
            rows = verify(sc,index,plan,source,decisions['role'],task,tools.get(task),parts)
            local.extend(dict(context=source['context_id'],task=task,**r) for r in rows)
        full = {r['row'] for r in local if r['task']=='ground' and r['status']=='graph_verified'}
        ground_decision = index.bind(short,source)
        rows = verify(sc,index,short,source,ground_decision,'ground_only',None,parts,skip=full)
        local.extend(dict(context=source['context_id'],task='ground_only',**r) for r in rows)
        table['merged'],graph = check_table(sc,source,parts,tools,table['decisions'],local,
                                            ground_fn,ground_decision)
        if graph:
            table['graph_file'] = f'graphs/{i:03d}.json'
            write(output/table['graph_file'],dict(context_id=source['context_id'],schema_sha256=digest(sc),**graph))
        observations.extend(local)
        if i%10==0:
            print('Tables checked',i,flush=True)
    if not observations:
        raise ValueError('No eligible rows')
    write(output/'catalog.json',dict(compiled=matches,excluded=rejected))
    summary = dict(tables=len(report),pages=len(pages),schema_sha256=digest(sc),scores=counts,
                   merged=Counter(t['merged']['status'] for t in report),
                   table_calls=Counter(r['table_call'] for r in observations if 'table_call' in r),
                   fallback=fid_short,rows={task:Counter(r['status'] for r in observations if r['task']==task)
                                            for task in [*plans,'ground_only']})
    write(output/'plans.json',report)
    write(output/'rows.json',observations)
    write(output/'summary.json',summary)
    print(summary)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
