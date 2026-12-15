"""Run the upstream OntoGPT SPIRES engine offline on v6 schema projections and training rows."""
import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read, sha
from replay_schema_impact_v6 import captain_function
from study_linkml_v6 import mentions
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.sequential_schema_v4 import digest
from fibo_hybridqa.spires_v6 import compile_function, compile_projection, candidate_graph


TASKS = {'captain':('Team',['teamCaptain']),
         'scorer':('TopScorerRecord',['topScorerClub']),
         'venue':('Club',['homeGround','stadiumCapacity'])}


def flat_template(plan):
    template = deepcopy(plan['template'])
    template['slots'] = {k:v for k,v in template['slots'].items() if v['range'] not in template['classes']}
    template['classes'] = {'Observation':dict(tree_root=True,slots=list(template['slots']))}
    return template


def nest(plan,flat):
    t = plan['template']
    def expand(cls):
        result = {}
        for name in t['classes'][cls]['slots']:
            target = t['slots'][name]['range']
            if target in t['classes']:
                result[name] = expand(target)
            elif name in flat:
                result[name] = flat[name]
        return result
    return expand(plan['root'])


def cases(train,sources):
    # Fixed exploratory fixtures. No questions or QA labels. The table capacity is withheld.
    for kind,n,rows in [('captain',35,[1,2,3,10,12]),('sponsor',35,[1,2,3,4,5]),('scorer',4,[16,17,18]),
                        ('venue',2,[2,4,7,9,10])]:
        folder = train/'questions'/f'{n:03d}'
        source = sources[read(folder/'result.json')['context_id']]
        headers = {c['column']:c['raw_text'] for c in source['table']['cells'] if c['row']==0}
        for r in rows:
            cells = {headers[c['column']]:c for c in source['table']['cells'] if c['row']==r}
            def bind(header):
                c = cells[header]
                return dict(source_id=c['id'],quote=c['raw_text'])
            title = next(p for p in source['paragraphs'] if p.get('source_uid')=='title')
            bindings = {}
            negative = False
            if kind in ('captain','sponsor'):
                field,header = ('personName','Captain') if kind=='captain' else ('sponsorName','Shirt sponsor')
                bindings = {'teamLabel':bind('Team'),field:bind(header)}
                negative = not cells[header]['raw_text'].strip()
                text = '\n'.join(f"{name}: {cell['raw_text']}" for name,cell in cells.items())
            elif kind=='scorer':
                bindings = dict(topScorerSeasonLabel=bind('Season'),playerName=bind('Best scorers'),
                                clubName=bind('Team'),competitionName=dict(source_id=title['id'],quote=title['text']))
                text = 'Competition: '+title['text']+'\n'+'\n'.join(
                    f"{name}: {cell['raw_text']}" for name,cell in cells.items())
            else:
                stadium = cells['Stadium']
                wiki, = stadium['links']
                page, = [p for p in source['paragraphs'] if p.get('wiki_id')==wiki
                         and stadium['id'] in p['linked_cells']]
                hit, = mentions(page['text'])
                bindings = dict(clubName=bind('Team'),stadiumName=bind('Stadium'),
                                stadiumCapacity=dict(source_id=page['id'],quote=hit['quote'],
                                                     via=stadium['id'],count_unit='people'))
                text = (f"Club: {cells['Team']['raw_text']}\nHome ground: {stadium['raw_text']}\n"
                        f"Linked stadium article: {page['text']}")
            yield dict(id=f'{kind}_{n}_{r}',kind=kind,source=source,bindings=bindings,
                       text=text,negative=negative)


def run_worker(python,batch):
    worker = Path(__file__).with_name('spires_worker_v6.py').resolve()
    # Exclude provider credentials and use an empty working directory.
    env = {k:v for k,v in os.environ.items() if k.upper() in
           ('SYSTEMROOT','TEMP','TMP','APPDATA','LOCALAPPDATA','USERPROFILE','PATH','WINDIR','PROGRAMDATA')}
    import tempfile
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.run([str(python.resolve()),'-I','-B','-X','utf8',str(worker)],
                              input=json.dumps(batch).encode(),stdout=subprocess.PIPE,
                              env=env,cwd=cwd,timeout=1200,check=True)
    result = json.loads(proc.stdout)
    if [r['id'] for r in result['results']]!=[j['id'] for j in batch['jobs']]:
        raise ValueError('Incomplete or reordered inference batch')
    result['worker_sha256'] = sha(worker)
    return result


def anchored(plan,item):
    """Use deterministic table and title fields, asking SPIRES only for passage literals."""
    template = flat_template(plan)
    fixed = {}
    for name in list(template['slots']):
        binding = item['bindings'][plan['mapping'][name]]
        if 'via' not in binding:
            fixed[name] = binding['quote']
            del template['slots'][name]
    template['classes']['Observation']['slots'] = list(template['slots'])
    return template,fixed


def classify_empty(kind,obj):
    role,key = ('team_captain','person_name') if kind=='captain' else ('team_shirt_sponsor','sponsor_name')
    value = (obj.get(role) or {}).get(key,'')
    if value.strip().casefold() in ('','null','none','n/a','-','unknown','not specified','not provided'):
        return 'abstain'
    return 'unsupported_prediction'


def run(train,output,python):
    if output.resolve().is_relative_to(train.resolve()):
        raise ValueError('Use an output outside training')
    _,sources = training_sources(train)
    schema = read(train/'schema_final.json')
    library = {f['id']:f for f in read(train/'functions_final.json')}
    sponsor = library['get_shirt_sponsor_by_team']
    captain = captain_function(sponsor,schema)
    plans = {k:compile_projection(schema,*task) for k,task in TASKS.items()}
    plans['sponsor'] = compile_function(schema,sponsor)
    coverage = {}
    for fid,fn in library.items():
        try:
            coverage[fid] = dict(root=compile_function(schema,fn)['root'])
        except ValueError as exc:
            coverage[fid] = dict(review=str(exc))
    fixtures = list(cases(train,sources))
    templates,jobs,fixed = {},[],{}
    for k,plan in plans.items():
        templates[k] = plan['template']
        templates[k+'_flat'] = flat_template(plan)
    for x in fixtures:
        projection, fixed[x['id']] = anchored(plans[x['kind']],x)
        if projection['slots']:
            templates[x['id']+'_anchored'] = projection
            jobs.append(dict(id=x['id']+'_anchored',template=x['id']+'_anchored',text=x['text']))
        for suffix in ('','_flat'):
            jobs.append(dict(id=x['id']+suffix,template=x['kind']+suffix,text=x['text']))
    output.mkdir(parents=True,exist_ok=False)
    def save(name,value):
        with (output/name).open('x',encoding='utf8') as stream:
            json.dump(value,stream,ensure_ascii=False,indent=2)
    save('templates.json',templates)
    save('compilation.json',coverage)
    result = run_worker(python,dict(templates=templates,jobs=jobs))
    records = {r['id']:r for r in result.pop('results')}
    report,stats = [],{}
    for x in fixtures:
        for mode,suffix in [('recursive',''),('flat','_flat'),('anchored','_anchored')]:
            key = x['id']+suffix
            r = records[key] if key in records else dict(id=key,prompts=[],tokens=0,candidate={})
            kind = x['kind']
            plan = plans[kind]
            counts = stats.setdefault(mode,{}).setdefault(kind,Counter())
            counts.update(cases=1,calls=len(r['prompts']),tokens=r['tokens'])
            entry = dict(id=r['id'],source=x['source']['context_id'],input_sha256=digest(x['text']),
                         prompts=r['prompts'],negative=x['negative'])
            report.append(entry)
            if 'error' in r:
                entry.update(status='parse_error',reason=r['error'])
            else:
                values = r['candidate']
                if mode=='anchored':
                    values = {**values,**fixed[x['id']]}
                obj = values if not suffix else nest(plan,values)
                if x['negative']:
                    entry['status'] = classify_empty(kind,obj)
                else:
                    try:
                        graph = candidate_graph(schema,plan,x['source'],x['bindings'],obj)
                    except (ValueError,ArithmeticError) as exc:
                        entry.update(status='review',reason=str(exc)[:160])
                    else:
                        entry['status'] = 'verified'
                        if kind in ('captain','sponsor'):
                            tool,role,field = ((captain,'teamCaptain','personName') if kind=='captain'
                                               else (sponsor,'teamShirtSponsor','sponsorName'))
                            value = run_function(tool,{'team_label':x['bindings']['teamLabel']['quote']},
                                                 schema,enrich(schema,graph),prepared=True)
                            roles = {f['id'] for f in graph['object_facts'] if f['predicate']==role}
                            if (value['value']!=[x['bindings'][field]['quote']] or
                                    not roles.intersection(value['fact_ids'])):
                                raise ValueError('Team function failed evidence check')
                            counts['tool_verified'] += 1
                        save(r['id']+'.json',dict(context_id=x['source']['context_id'],
                             schema_sha256=digest(schema),graph=graph))
            counts[entry['status']] += 1
            print(entry['id'],entry['status'],entry.get('reason',''),flush=True)
    save('checks.json',report)
    result.update(stats=stats,schema_sha256=digest(schema),templates_sha256=digest(templates),
                  compiled=sum('root' in record for record in coverage.values()),functions=len(library))
    save('summary.json',result)
    print(json.dumps(stats,indent=2))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--worker-python',required=True,type=Path)
    args = parser.parse_args()
    run(args.train,args.output,args.worker_python)
