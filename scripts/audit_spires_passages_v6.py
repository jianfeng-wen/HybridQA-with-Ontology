"""Use the local SPIRES worker on distinct, unseen stadium pages missed by the simple pattern."""
import argparse
from collections import Counter
from pathlib import Path
import re

from audit_domain_kernel_v6 import training_sources
from experiment_data_hybridqa_v1 import read,sha
from study_linkml_v6 import LEAGUE,mentions,write
from study_spires_v6 import run_worker,flat_template,nest
from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
from fibo_hybridqa.hybridqa_data import adapt_source,digest
from fibo_hybridqa.spires_v6 import candidate_graph,compile_projection


NUMBERS = re.compile(r'(?<![\d,])(?:[1-9]\d{0,2},\d{3}|[1-9]\d{2,5})(?![\d,])')


def evidence(text,value):
    """A conservative, English-only check. The entire paragraph stays available for review."""
    if not value or value.strip().casefold() in ('n/a','none','null','unknown','not specified','not provided'):
        return 'abstain',None
    if not re.fullmatch(r'(?:[1-9]\d{2,5}|[1-9]\d{0,2},\d{3})',value):
        return 'format',None
    hits = list(NUMBERS.finditer(text))
    found = [m for m in hits if m[0].replace(',','')==value.replace(',','')]
    if len(found)!=1:
        return 'no_unique_span',None
    m, = found
    if sum(',' in h[0] for h in hits)>1:
        return 'review_multiple',None
    sentence = text[text.rfind(' . ',0,m.start())+3 if ' . ' in text[:m.start()] else 0:
                    text.find(' . ',m.end()) if ' . ' in text[m.end():] else len(text)]
    if re.search(r'\b(approximately|around|about|under|over|more than|less than|stand|attendance|'
                 r'residents|planned|will|formerly|before|until|previously|was|up to)\b',sentence,re.I):
        return 'review_scope',None
    if not (re.search(r'\bcapacity(?: of the (?:football )?stadium)? (?:is |for |of )?$',
                      text[max(0,m.start()-60):m.start()],re.I)
            or re.match(r'(?:-capacity\b|-seat\b| (?:seats|spectators)\b)',text[m.end():],re.I)):
        return 'review_role',None
    return 'matched',dict(quote=m[0],span=[m.start(),m.end()],sentence=sentence)


def rule_only(text):
    """Use the exact same verifier on all candidate numbers, with no model ranking."""
    values = {m[0].replace(',','') for m in NUMBERS.finditer(text)}
    accepted = [v for v in values if evidence(text,v)[0]=='matched']
    return accepted[0] if len(accepted)==1 else None


def run(train,audit,output,python):
    _,sources = training_sources(train)
    schema = read(train/'schema_final.json')
    old = read(audit/'summary.json')
    if old['schema_sha256']!=digest(schema):
        raise ValueError('Different S')
    seen = {p['wiki_id'] for s in sources.values() for p in s['paragraphs'] if p['kind']=='linked_passage'}
    plan = compile_projection(schema,'Stadium',['stadiumCapacity'])
    template = flat_template(plan)
    template['classes']['Observation']['slots'] = ['stadium_capacity']
    del template['slots']['stadium_name']
    template['slots']['stadium_capacity']['description'] = (
        'Exact current whole stadium spectator capacity, digits only. If absent, ambiguous, approximate, '
        'historical only, a stand or an attendance figure, omit the field.')
    selected = {}
    tables = {t['uid']:t for t in read(audit/'tables.json')}
    rows_by_table = {}
    for r in read(audit/'observations.json'):
        rows_by_table.setdefault(r['uid'],[]).append(r)
    data = HYBRIDQA_ROOT/'WikiTables-WithLinks'
    for table in tables.values():
        cols = table['selected']['repeated']
        if not cols or not LEAGUE.fullmatch(table['uid']):
            continue
        path = data/'tables_tok'/(table['uid']+'.json')
        linked = data/'request_tok'/path.name
        if sha(path)!=table['sha256'] or sha(linked)!=table['linked_sha256']:
            raise ValueError('Raw table or text changed')
        source = adapt_source(read(path),read(linked),'slot_audit')
        pages = {p['wiki_id']:p for p in source['paragraphs'] if p['kind']=='linked_passage'}
        eligible = {r['row'] for r in rows_by_table.get(table['uid'],[]) if r.get('wiki_id')}
        for c in source['table']['cells']:
            if c['column']!=cols['stadiumName'] or c['row'] not in eligible or len(c['links'])!=1:
                continue
            wiki = c['links'][0]
            if wiki in seen or wiki in selected:
                continue
            page = pages[wiki]
            if c['id'] in page['linked_cells'] and not mentions(page['text']):
                selected[wiki] = (source,c,page)
    if not selected or output.resolve().is_relative_to(train.resolve()) or output.resolve().is_relative_to(audit.resolve()):
        raise ValueError('Need unseen passages and a separate output')
    output.mkdir(parents=True,exist_ok=False)
    jobs = [dict(id=f'passage_{i:03d}',template='capacity',text=selected[wiki][2]['text'])
            for i,wiki in enumerate(sorted(selected))]
    result = run_worker(python,dict(templates={'capacity':template},jobs=jobs))
    records = []
    for wiki,r in zip(sorted(selected),result.pop('results'),strict=True):
        source,c,page = selected[wiki]
        candidate = r.get('candidate',{}).get('stadium_capacity')
        status,hit = evidence(page['text'],candidate)
        if 'error' in r:
            status = 'parse_error'
        if hit:
            bindings = dict(stadiumName=dict(source_id=c['id'],quote=c['raw_text']),
                            stadiumCapacity=dict(source_id=page['id'],quote=hit['quote'],
                                                 via=c['id'],count_unit='people'))
            obj = nest(plan,dict(stadium_name=c['raw_text'],stadium_capacity=candidate))
            graph = candidate_graph(schema,plan,source,bindings,obj)
            write(output/(r['id']+'.json'),dict(graph=graph,evidence=hit,context_id=source['context_id']))
        baseline = rule_only(page['text'])
        accepted = candidate.replace(',','') if hit else None
        records.append(dict(id=r['id'],wiki=wiki,candidate=candidate,status=status,prompts=r['prompts'],
                            rule_only=baseline,matched_by_both=bool(accepted and accepted==baseline),
                            passage_sha256=digest(page['text'])))
    result.update(pages=len(records),status=Counter(r['status'] for r in records),
                  rule_only=sum(r['rule_only'] is not None for r in records),
                  matched_by_both=sum(r['matched_by_both'] for r in records),
                  schema_sha256=digest(schema),source_manifest=sha(audit/'tables.json'))
    write(output/'checks.json',records)
    write(output/'summary.json',result)
    print(result['status'])


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('train','audit','output','worker-python'):
        parser.add_argument('--'+key,type=Path,required=True)
    args = parser.parse_args()
    run(args.train,args.audit,args.output,args.worker_python)
