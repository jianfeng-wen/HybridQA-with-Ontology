"""Prepare a page-disjoint football 35/15 split without writing to HybridQA."""
from collections import Counter,defaultdict
import json
from pathlib import Path
from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
import random
import re
from fibo_hybridqa.hybridqa_data import adapt_source,adapt_question,page_key,digest,sha,sampled_source

ROOT=Path(__file__).resolve().parents[1]
RAW=HYBRIDQA_ROOT
WIKI=RAW/'WikiTables-WithLinks'
OUT=ROOT/'outputs/hybridqa_football_35_15_v1/prepared'
SEED=20261204
TITLE_PATTERN=re.compile(r'FIFA|UEFA|Premier_League|Bundesliga|La_Liga|Serie_A|association_football',re.I)
EXCLUDE=re.compile(r'Indian.Premier.League|cricket|rugby|american.football|australian.rules|futsal|beach.soccer',re.I)
FOOTBALL=re.compile(r'\b(?:football|soccer|fifa|uefa|bundesliga|la liga|serie a)\b',re.I)
QUOTAS={'train':{'players':8,'clubs':16,'competitions':11},'test':{'players':1,'clubs':8,'competitions':6}}


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


class Inputs:
    def __init__(self):self.hashes={};self.cache={}
    def read(self,path):
        path=path.resolve()
        if path not in self.cache:
            content=path.read_bytes();self.hashes[str(path)]=__import__('hashlib').sha256(content).hexdigest()
            self.cache[path]=json.loads(content.decode('utf-8'))
        return self.cache[path]
    def verify(self):
        if any(sha(path)!=value for path,value in self.hashes.items()):raise ValueError('Original inputs changed during preparation')


def classify(table):
    title=table['title'];context=' '.join(table.get(k,'') for k in ('title','intro','section_title','section_text'))
    if EXCLUDE.search(title):return None,'excluded_non_association_football'
    match=FOOTBALL.search(context)
    if not match:return None,'no_football_context_marker'
    headers=' '.join(c[0] for c in table['header']).lower()
    if re.search(r'\bplayer\b|scorer|goalscorer|\bapps\b',headers):group='players'
    elif re.search(r'stadium|ground|capacity|coach|captain|manager',headers):group='clubs'
    elif re.search(r'\bteam\b|\bteams\b|\bclub\b|\bclubs\b|winner|champion|\bleague\b',headers):group='competitions'
    else:return None,'outside_core_player_club_competition_structure'
    if not 3<=len(table['data'])<=20 or not 2<=len(table['header'])<=10:return None,'outside_declared_table_size'
    start=max(0,match.start()-50);end=min(len(context),match.end()+100)
    return group,context[start:end]


def select(candidates,quotas,seed,forbidden_pages=()):
    rng=random.Random(seed);by_group=defaultdict(list)
    for row in sorted(candidates,key=lambda r:r['table_id']):by_group[row['group']].append(row)
    for rows in by_group.values():rng.shuffle(rows)
    pages=set(forbidden_pages);chosen=[]
    # Rare player tables are reserved first; no difficulty/answer filter is used.
    for group,n in quotas.items():
        available=[r for r in by_group[group] if r['page_key'] not in pages]
        picked=[]
        for row in available:
            if row['page_key'] in pages:continue
            picked.append(row);pages.add(row['page_key'])
            if len(picked)==n:break
        if len(picked)!=n:raise ValueError(f'Cannot fill {group}: need {n}, found {len(picked)}')
        chosen+=picked
    # Interleave the groups to avoid a 35-round single-subtopic block.
    queues={group:[r for r in chosen if r['group']==group] for group in quotas};ordered=[]
    while any(queues.values()):
        for group in quotas:
            if queues[group]:ordered.append(queues[group].pop(0))
    for row in ordered:
        row['selected_question']=rng.choice(sorted(row['questions'],key=lambda q:q['question_id']))
    return ordered


def run():
    if OUT.resolve().is_relative_to(RAW.resolve()):raise ValueError('Output must be outside the original dataset')
    if OUT.exists():raise FileExistsError('Fresh output required; selection is never silently overwritten')
    inputs=Inputs();mapping=inputs.read(WIKI/'windows_filename_map.json')
    train=inputs.read(RAW/'HybridQA/released_data/train.json');dev=inputs.read(RAW/'HybridQA/released_data/dev.json')
    metric=RAW/'HybridQA/evaluate_script.py';inputs.hashes[str(metric.resolve())]=sha(metric)
    dev_pages={re.sub(r'_\d+$','',q['table_id']).casefold() for q in dev}
    def file_for(folder,tid):
        relative=f'{folder}/{tid}.json';path=(WIKI/mapping.get(relative,relative)).resolve()
        if not path.is_relative_to(WIKI.resolve()):raise ValueError('Invalid filename mapping')
        return path
    catalogs={};rejected={};read_tables={}
    for split,questions in [('train',train),('test',dev)]:
        grouped=defaultdict(list)
        for q in questions:grouped[q['table_id']].append(q)
        candidates=[];skips=Counter()
        for tid,qs in sorted(grouped.items()):
            if not TITLE_PATTERN.search(tid):continue
            if EXCLUDE.search(tid):skips['excluded_non_association_football']+=1;continue
            if split=='train' and re.sub(r'_\d+$','',tid).casefold() in dev_pages:
                skips['page_occurs_in_official_dev']+=1;continue
            table_path=file_for('tables_tok',tid);passage_path=file_for('request_tok',tid)
            if not table_path.is_file() or not passage_path.is_file():skips['missing_source_file']+=1;continue
            table=inputs.read(table_path)
            if table['uid']!=tid:raise ValueError('Table UID mismatch; check Windows filename map')
            group,evidence=classify(table)
            if group is None:skips[evidence]+=1;continue
            passages=inputs.read(passage_path)
            try:source=adapt_source(table,passages,split)
            except ValueError:skips['invalid_or_missing_linked_context']+=1;continue
            if not any(p['kind']=='linked_passage' for p in source['paragraphs']):skips['no_linked_passages']+=1;continue
            fingerprint=digest({'header':table['header'],'data':table['data'],
                'paragraphs':[(p.get('wiki_id',p['source_uid']),p['text']) for p in source['paragraphs']]})
            row={'table_id':tid,'title':table['title'],'page_key':page_key(table),'group':group,
                'headers':[c[0] for c in table['header']],'data_rows':len(table['data']),
                'linked_passages':sum(p['kind']=='linked_passage' for p in source['paragraphs']),
                'context_chars':sum(len(p['text']) for p in source['paragraphs'])+sum(len(c['raw_text']) for c in source['table']['cells']),
                'theme_evidence':evidence,'source_table':str(table_path),'source_passages':str(passage_path),
                'context_fingerprint':fingerprint,'questions':qs}
            candidates.append(row);read_tables[(split,tid)]=source
        catalogs[split]=candidates;rejected[split]=dict(skips)
    selected_test=select(catalogs['test'],QUOTAS['test'],SEED+1)
    selected_train=select(catalogs['train'],QUOTAS['train'],SEED,{r['page_key'] for r in selected_test})
    manifest={'version':'hybridqa-football35-15-v1','seed':SEED,'topic':'association football',
        'source_splits':{'train':'released_data/train.json','test':'released_data/dev.json'},
        'selection_policy':{'one_question_per_main_page':True,'max_questions_per_table':1,
            'table_rows':[3,20],'table_columns':[2,10],'all_linked_passages_retained':True,
            'question_or_answer_used_for_topic':False,'answer_or_performance_used_for_selection':False,
            'train_excludes_all_official_dev_table_page_ids':True,
            'main_table_pages_disjoint':True,'linked_entity_pages_may_overlap':True},
        'quotas':QUOTAS,'candidate_counts':{s:dict(Counter(r['group'] for r in rows)) for s,rows in catalogs.items()},
        'rejected_tables':rejected,'splits':{}}
    OUT.mkdir(parents=True)
    link_sets={};fingerprints={}
    for split,selection in [('train',selected_train),('test',selected_test)]:
        folder=OUT/split;folder.mkdir();sources=[];questions=[];gold=[];records=[];link_sets[split]=set()
        fingerprints[split]={r['context_fingerprint'] for r in selection}
        for n,row in enumerate(selection,1):
            source=read_tables[(split,row['table_id'])];q,g=adapt_question(row['selected_question'],source,n)
            sources.append(source);questions.append(q);gold.append(g)
            record={k:v for k,v in row.items() if k not in ('questions','selected_question')}
            record.update(sequence=n,question_id=q['id'],context_id=source['context_id'],original_question_id=q['source_uid'])
            records.append(record)
            link_sets[split].update(p['wiki_id'] for p in source['paragraphs'] if p['kind']=='linked_passage')
        for name,rows in [('sources.jsonl',sources),('questions.jsonl',questions),('gold.jsonl',gold)]:
            (folder/name).write_text(''.join(json.dumps(v,ensure_ascii=False)+'\n' for v in rows),encoding='utf-8')
        (folder/'questions_zh.md').write_text('# '+('训练' if split=='train' else '评测')+'问题清单\n\n'
            +'| 序号 | 表格 | 子主题 | 原问题 |\n|---|---|---|---|\n'
            +'\n'.join('| '+' | '.join(str(v).replace('|','/').replace('\n',' ') for v in [n,r['title'],r['group'],q['question']])+' |' for n,(r,q) in enumerate(zip(selection,questions),1))+'\n',encoding='utf-8')
        manifest['splits'][split]={'questions':len(questions),'contexts':len(sources),'main_pages':len(selection),
            'selection':records,'file_hashes':{name:sha(folder/name) for name in ['sources.jsonl','questions.jsonl','gold.jsonl']}}
    if fingerprints['train']&fingerprints['test']:raise ValueError('Duplicate train/test contexts')
    manifest['shared_linked_entity_pages']=sorted(link_sets['train']&link_sets['test'])
    manifest['shared_linked_entity_page_count']=len(manifest['shared_linked_entity_pages'])
    manifest['raw_inputs_sha256']=inputs.hashes;inputs.verify()
    manifest['raw_input_integrity']={'read_files':len(inputs.hashes),'unchanged':True,'scope':'every original file read by this preparation'}
    save(OUT/'candidate_catalog.json',{s:[{k:v for k,v in r.items() if k not in ('questions','selected_question')} for r in rows] for s,rows in catalogs.items()})
    save(OUT/'selection_manifest.json',manifest)
    save(OUT/'sampled_source_example.json',sampled_source(read_tables[('train',selected_train[0]['table_id'])]))
    print(json.dumps({'output':str(OUT),'splits':{s:{k:v for k,v in r.items() if k not in ('selection','file_hashes')} for s,r in manifest['splits'].items()},
        'raw_files_checked':len(inputs.hashes),'raw_unchanged':True,'shared_linked_entity_pages':manifest['shared_linked_entity_page_count']},ensure_ascii=True,indent=2))


if __name__=='__main__':run()
