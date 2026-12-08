"""Freeze a new, context-disjoint 35/15 TAT-QA selection before model calls."""
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path
import random
from fibo_hybridqa.data import adapt_context

ROOT=Path(__file__).resolve().parents[1]
RAW=Path('D:/研究生/知识图谱/数据集/TAT-QA/dataset_raw')
OUT=ROOT/'outputs/new_35_15_qwen_judge_v5'
SEED=20261204


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def fingerprint(r):return hashlib.sha256(json.dumps([r['table']['table'],[p['text'] for p in r['paragraphs']]],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
def write_lines(path,items):path.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in items),encoding='utf-8')


def select(records,quotas,rng,excluded_uids,excluded_fingerprints):
    eligible=[r for r in records if r['table']['uid'] not in excluded_uids and fingerprint(r) not in excluded_fingerprints]
    # Answer type only controls task coverage; answers/derivations are not scored or inspected for selection.
    selected=[];used_q=set();used_context=Counter();pool=defaultdict(list)
    for r in eligible:
        for q in r['questions']:
            if q['question'].strip():pool[q['answer_type']].append((r,q))
    for values in pool.values():rng.shuffle(values)
    for kind in ('count','multi-span','span','arithmetic'):
        for _ in range(quotas[kind]):
            options=[(r,q) for r,q in pool[kind] if q['uid'] not in used_q and used_context[r['table']['uid']]<3]
            if not options:raise ValueError('Cannot fill answer type '+kind)
            reused=[x for x in options if used_context[x[0]['table']['uid']]>0]
            r,q=(reused or options)[0]
            selected.append((r,q));used_q.add(q['uid']);used_context[r['table']['uid']]+=1
    context_order={}
    for r,q in selected:context_order.setdefault(r['table']['uid'],len(context_order))
    return sorted(selected,key=lambda pair:(context_order[pair[0]['table']['uid']],pair[1]['order']))


def run():
    prepared=OUT/'prepared'
    if (prepared/'selection_manifest.json').exists():raise FileExistsError('Selection already frozen; do not resample')
    old=read(ROOT/'configs/six_arm_35_15.json');old_uids={s['uid'] for group in ('train','inference') for s in old[group]}
    old_fingerprints=set()
    for name in ('tatqa_dataset_train.json','tatqa_dataset_test_gold.json'):
        old_fingerprints.update(fingerprint(r) for r in read(RAW/name) if r['table']['uid'] in old_uids)
    train=select(read(RAW/'tatqa_dataset_train.json'),{'arithmetic':20,'span':10,'multi-span':3,'count':2},random.Random(SEED),old_uids,old_fingerprints)
    train_uids={r['table']['uid'] for r,q in train};train_fp={fingerprint(r) for r,q in train}
    test=select(read(RAW/'tatqa_dataset_test_gold.json'),{'arithmetic':9,'span':4,'multi-span':1,'count':1},random.Random(SEED+1),old_uids|train_uids,old_fingerprints|train_fp)
    spec={'version':'new-35-15-v5','seed':SEED,'old_contexts_excluded':sorted(old_uids),
          'source_policy':'original train / original test_gold, separate context and content; max3 questions/context; answer-type stratification only',
          'raw_hashes':{n:sha(RAW/n) for n in ('tatqa_dataset_train.json','tatqa_dataset_test_gold.json')},'splits':{}}
    for split,chosen in [('train',train),('test',test)]:
        folder=prepared/split;folder.mkdir(parents=True,exist_ok=True)
        sources={};questions=[];gold=[];selection=[]
        for n,(raw,q) in enumerate(chosen,1):
            source,qs,_=adapt_context(raw,split);sources[source['context_id']]=source
            question=next(x for x in qs if x['source_uid']==q['uid']);question['sequence']=n
            questions.append(question);gold.append({'id':question['id'],'reference':{'kind':'original_tatqa','record':q}})
            selection.append({'sequence':n,'question_id':question['id'],'context_id':source['context_id'],'table_uid':raw['table']['uid'],
                'raw_question_uid':q['uid'],'answer_type':q['answer_type'],'answer_from':q['answer_from'],'content_sha256':fingerprint(raw)})
        write_lines(folder/'sources.jsonl',sources.values());write_lines(folder/'questions.jsonl',questions);write_lines(folder/'gold.jsonl',gold)
        spec['splits'][split]={'questions':len(questions),'contexts':len(sources),'answer_types':dict(Counter(x['answer_type'] for x in selection)),
            'selection':selection,'file_hashes':{n:sha(folder/n) for n in ('sources.jsonl','questions.jsonl','gold.jsonl')}}
    assert len(train)==35 and len(test)==15
    assert not train_uids&{r['table']['uid'] for r,q in test}
    (prepared/'selection_manifest.json').write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding='utf-8')
    print({s:{k:v for k,v in d.items() if k not in ('selection','file_hashes')} for s,d in spec['splits'].items()})


if __name__=='__main__':run()
