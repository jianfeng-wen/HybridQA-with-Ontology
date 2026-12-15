"""Offline LinkML slot induction and stadium capacity evidence audit. Never update S or G."""
import argparse
from collections import Counter, defaultdict
from importlib.metadata import version
import json
from pathlib import Path
import re
import unicodedata

from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
from fibo_hybridqa.hybridqa_data import adapt_source, digest, page_key, sha

ROOT = Path(__file__).resolve().parents[1]
PREPARED = ROOT/'outputs/hybridqa_football_35_15_v1/prepared'
LEAGUE = re.compile(r'^\d{4}_(?:(?:Belarusian|Kenyan|Faroe_Islands|Kazakhstan|Armenian|Thai)_Premier_League|Malaysia_Super_League|S\.League|Latvian_Higher_League)_\d+$')
NUMBER = r'(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]{2,5})'
CAPACITY = re.compile(r'\b(?:capacity (?:of |is |: )?|holds (?:up to )?|seats |can accommodate )'
                      r'('+NUMBER+r')(?![\d,.]\d|\d|[–-]\d)', re.I)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    with path.open('x',encoding='utf-8') as stream:
        json.dump(data,stream,ensure_ascii=False,indent=2)


def norm(text):
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())


def learn(sources, graphs, fields):
    """Count distinct training article pages, not rows. Only verbatim data-fact witnesses."""
    evidence = {field:defaultdict(set) for field in fields}
    for graph in graphs:
        source = sources[graph['context_id']]
        cells = {c['id']:c for c in source['table']['cells']}
        labels = {c['column']:norm(c['raw_text']) for c in cells.values() if c['row']==0}
        for f in graph['data_facts']:
            field = f['predicate']
            if field not in evidence or f['id'].startswith('Axiom_'):
                continue
            for ev in f['evidence']:
                c = cells.get(ev['source_id'])
                if not c or not c['row'] or c['raw_text']!=ev['quote'] or not c['raw_text'].strip():
                    continue
                header = labels[c['column']]
                if header:
                    evidence[field][header].add(page_key(source['table']))
    return {k:{h:len(pages) for h,pages in group.items()} for k,group in evidence.items()}


def compile_template(schema,counts,minimum=2):
    """Project one hand-selected competency question into a typed, read-only extraction template."""
    props = {p['id']:p for k in ('data_properties','object_properties') for p in schema[k]}
    classes = {c['id']:c for c in schema['classes']}
    edge = props['homeGround']
    src,dst = edge['domain'],edge['range']
    cls,slots = {},{}
    for owner in (src,dst):
        [[key]] = classes[owner]['primary_key']
        if props[key]['domain']!=owner or props[key]['datatype']!='string':
            raise ValueError('Need a single string name key')
        cls[owner] = {'slots':[key]}
        slots[key] = dict(description=props[key]['description'],range='string',required=True,
                          aliases=[norm(owner)])
    cap = props['stadiumCapacity']
    if cap['domain']!=dst or cap['datatype']!='integer':
        raise ValueError('Capacity must be an integer field on the venue')
    cls[src]['slots'].append(edge['id'])
    cls[dst]['slots'].append(cap['id'])
    slots[edge['id']] = dict(range=dst,description=edge['description'],inlined=True)
    slots[cap['id']] = dict(range='integer',description=cap['description'],aliases=[norm(cap['label'])])
    for name,aliases in counts.items():
        if name not in slots or 'aliases' not in slots[name]:
            raise ValueError('Unexpected training field')
        slots[name]['aliases'] = sorted(set(slots[name]['aliases']) |
                                        {h for h,n in aliases.items() if n>=minimum})
    return dict(id='https://example.org/v6/stadium',name='stadium_observations',
                prefixes={'linkml':'https://w3id.org/linkml/','local':'https://example.org/v6/'},
                default_prefix='local',imports=['linkml:types'],classes=cls,slots=slots)


def read_slots(template):
    from linkml_runtime import SchemaView
    import yaml
    view = SchemaView(yaml.safe_dump(template,sort_keys=False))
    club = {s.name:s for s in view.class_induced_slots('Club')}
    stadium = {s.name:s for s in view.class_induced_slots(club['homeGround'].range)}
    if stadium['stadiumCapacity'].range!='integer' or not stadium['stadiumName'].required:
        raise ValueError('LinkML projection lost the slot contract')
    return {k:set(s.aliases) for k,s in {**club,**stadium}.items() if s.aliases}


def columns(headers, slots):
    selected = {}
    for field,labels in slots.items():
        matches = [i for i,h in enumerate(headers) if norm(h) in labels]
        if len(matches)!=1:
            return None
        selected[field] = matches[0]
    return selected if len(set(selected.values()))==len(selected) else None


def mentions(text):
    return [dict(value=int(m[1].replace(',','')),span=[m.start(),m.end()],quote=m[0])
            for m in CAPACITY.finditer(text)]


def audit_row(cells,pages,seen):
    team,venue,capacity = [cells[k] for k in ('clubName','stadiumName','stadiumCapacity')]
    result = dict(row=venue['row'],cells={k:c['id'] for k,c in cells.items()})
    value = capacity['raw_text'].strip()
    if (not all(c['raw_text'].strip() and len(c['links'])<=1 for c in cells.values())
            or not re.fullmatch(NUMBER,value)):
        return dict(result,status='review_row')
    result.update(table_value=int(value.replace(',','')),venue=venue['raw_text'],team=team['raw_text'])
    if not venue['links']:
        return dict(result,status='no_link')
    page = pages.get(venue['links'][0])
    if not page or venue['id'] not in page['linked_cells']:
        return dict(result,status='broken_link')
    hits = mentions(page['text'])
    result.update(passage=page['id'],wiki_id=page['wiki_id'],seen_train=page['wiki_id'] in seen,hits=hits)
    numbers = {hit['value'] for hit in hits}
    if not numbers:
        return dict(result,status='no_pattern')
    if len(numbers)>1:
        return dict(result,status='multiple')
    return dict(result,status='agree' if numbers=={result['table_value']} else 'different')


def row_queries(observations,output):
    """Compare projecting by page alone with projecting the observation attributed to a cell."""
    from rdflib import Graph, Literal, Namespace, RDF, URIRef
    from rdflib.namespace import PROV
    local = Namespace('https://example.org/v6/')
    graph = Graph()
    graph.bind('local',local)
    expected,known = {},{}
    by_team = defaultdict(set)
    for item in observations:
        if 'wiki_id' not in item:
            continue
        page = URIRef(local['page/'+digest(item['wiki_id'])])
        cell = URIRef(item['cells']['stadiumCapacity'])
        if cell in expected:
            raise ValueError('Repeated observation address')
        expected[cell] = item['table_value']
        known[cell] = page
        graph.add((page,RDF.type,local.Stadium))
        def add(subject,source,value,kind):
            graph.add((subject,RDF.type,kind))
            graph.add((subject,local.venue,page))
            graph.add((subject,local.stadiumCapacity,Literal(value)))
            graph.add((subject,PROV.wasDerivedFrom,source))
        row = local['observation/'+digest(str(cell))]
        add(row,cell,item['table_value'],local.TableObservation)
        graph.add((row,local.tableId,Literal(item['uid'])))
        graph.add((row,local.teamLabel,Literal(item['team'])))
        graph.add((row,local.venueLabel,Literal(item['venue'])))
        graph.add((row,local.teamCell,URIRef(item['cells']['clubName'])))
        graph.add((row,local.venueCell,URIRef(item['cells']['stadiumName'])))
        by_team[item['uid'],item['team']].add(item['table_value'])
        for hit in item['hits']:
            address = [item['passage'],hit['span']]
            add(local['observation/'+digest(address)],URIRef(item['passage']),hit['value'],local.TextCandidate)
    if not expected:
        raise ValueError('No linked observations')
    target = output/'observations.ttl'
    with target.open('xb') as stream:
        graph.serialize(destination=stream,format='turtle',encoding='utf-8')
    # Reopen the persisted graph. No comparison against the original data until after the query.
    persisted = Graph().parse(target,format='turtle')
    def values(query):
        result = defaultdict(set)
        for k,v in persisted.query(query,initNs={'local':local,'prov':PROV}):
            result[k].add(int(v))
        return result
    scoped = values('SELECT ?cell ?n WHERE { ?x a local:TableObservation ; '
                    'prov:wasDerivedFrom ?cell ; local:stadiumCapacity ?n . }')
    if scoped!={k:{v} for k,v in expected.items()}:
        raise ValueError('Source-scoped query disagrees with parsed rows')
    stats = {'linked_rows':len(expected),'scoped_unique':len(scoped)}
    query = ('SELECT ?table ?team ?n WHERE { ?x a local:TableObservation ; '
             'local:tableId ?table ; local:teamLabel ?team ; local:stadiumCapacity ?n . }')
    recovered = defaultdict(set)
    for table,team,n in persisted.query(query,initNs={'local':local}):
        recovered[str(table),str(team)].add(int(n))
    if recovered!=by_team:
        raise ValueError('Team queries changed during RDF roundtrip')
    stats.update(table_team_keys=len(recovered),table_team_unique=sum(len(v)==1 for v in recovered.values()))
    for label,restriction in [('tables','?x a local:TableObservation .'),('pooled','')]:
        pooled = values('SELECT ?page ?n WHERE { '+restriction+
                        ' ?x local:venue ?page ; local:stadiumCapacity ?n . }')
        stats[label+'_ambiguous'] = sum(len(pooled[p])>1 for p in known.values())
    return stats


def run(train,output):
    data = HYBRIDQA_ROOT/'WikiTables-WithLinks'
    if any(output.resolve().is_relative_to(x.resolve()) for x in (train,PREPARED,HYBRIDQA_ROOT)):
        raise ValueError('Use a fresh output outside source directories')
    manifest = read(train/'manifest.json')
    selection = read(PREPARED/'selection_manifest.json')
    source_file = PREPARED/'train/sources.jsonl'
    if (manifest['selection_manifest_sha256']!=sha(PREPARED/'selection_manifest.json')
            or selection['splits']['train']['file_hashes'][source_file.name]!=sha(source_file)):
        raise ValueError('Training sources changed')
    sources = {s['context_id']:s for s in map(json.loads,source_file.read_text(encoding='utf8').splitlines())}
    excluded = {r['page_key'] for split in selection['splits'].values() for r in split['selection']}
    seen = {p['wiki_id'] for s in sources.values() for p in s['paragraphs'] if p['kind']=='linked_passage'}
    graphs = [read(train/'questions'/f'{n:03d}'/'graph_adopted.json') for n in manifest['indices']]
    schema = read(train/'schema_final.json')
    if set(sources)!={g['context_id'] for g in graphs} or graphs[-1]['schema_sha256']!=digest(schema):
        raise ValueError('Unexpected training contexts or final schema')
    counts = learn(sources,graphs,['clubName','stadiumName','stadiumCapacity'])
    templates = {k:compile_template(schema,counts,minimum=n)
                 for k,n in [('labels',len(graphs)+1),('one',1),('repeated',2)]}
    slots = {k:read_slots(t) for k,t in templates.items()}
    output.mkdir(parents=True,exist_ok=False)
    import yaml
    with (output/'template.yaml').open('x',encoding='utf-8') as stream:
        yaml.safe_dump(templates['repeated'],stream,sort_keys=False,allow_unicode=True)
    write(output/'support.json',counts)
    tables, observations = [],[]
    stats = {k:Counter() for k in templates}
    for path in sorted((data/'tables_tok').glob('*.json')):
        if not LEAGUE.fullmatch(path.stem):
            continue
        t = read(path)
        if page_key(t) in excluded:
            continue
        headers = [c[0] for c in t['header']]
        selected = {k:columns(headers,s) for k,s in slots.items()}
        table = dict(uid=t['uid'],sha256=sha(path),page=page_key(t),headers=headers,selected=selected,
                     rows=len(t['data']),capacity_header='capacity' in map(norm,headers))
        tables.append(table)
        for k,cols in selected.items():
            if cols:
                stats[k].update(tables=1,rows=len(t['data']),no_capacity=int(not table['capacity_header']))
        cols = selected['repeated']
        if not cols:
            continue
        linked = data/'request_tok'/path.name
        table['linked_sha256'] = sha(linked)
        source = adapt_source(t,read(linked),'slot_audit')
        pages = {p['wiki_id']:p for p in source['paragraphs'] if p['kind']=='linked_passage'}
        cells = {(c['row'],c['column']):c for c in source['table']['cells']}
        for row in range(1,len(t['data'])+1):
            bound = {k:cells[row,col] for k,col in cols.items() if (row,col) in cells}
            item = audit_row(bound,pages,seen) if len(bound)==3 else dict(row=row,status='review_row')
            observations.append(dict(uid=t['uid'],**item))
    if not observations:
        raise ValueError('No matching rows')
    statuses = Counter(x['status'] for x in observations)
    by_page = defaultdict(set)
    for r in observations:
        if 'wiki_id' in r:
            by_page[r['wiki_id']].add(r['table_value'])
    queries = row_queries(observations,output)
    summary = dict(linkml=version('linkml-runtime'),schema_sha256=digest(schema),excluded=len(excluded),
                   queries=queries,rdflib=version('rdflib'),
                   tables=len(tables),articles=len({t['page'] for t in tables}),
                   capacity_header=sum(t['capacity_header'] for t in tables),plans=stats,statuses=statuses,
                   unique_venues=len(by_page),varying_capacity=sum(len(v)>1 for v in by_page.values()),
                   new_venue_status=Counter(r['status'] for r in observations if r.get('seen_train') is False),
                   different_pages=len({r['wiki_id'] for r in observations if r['status']=='different'}))
    write(output/'tables.json',tables)
    write(output/'observations.json',observations)
    write(output/'summary.json',summary)
    print(json.dumps(summary,indent=2))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.output)
