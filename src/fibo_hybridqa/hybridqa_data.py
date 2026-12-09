"""Read-only HybridQA adaptation: source links, separate gold and official metrics.

The original dataset is never opened for writing. No traced answer nodes are used.
"""
import ast
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote,urlsplit


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def page_key(table):
    """Keep different tables on the same Wikipedia page in the same partition."""
    url=urlsplit(table['url'])
    return unquote(url.path).replace('_',' ').casefold().rstrip('/')


def adapt_source(table,passages,split):
    tid=table['uid'];cid=f'hybridqa:{split}:{tid}'
    rows=[table['header'],*table['data']];cells=[];linked={}
    for i,row in enumerate(rows):
        for j,cell in enumerate(row):
            if not isinstance(cell,list) or len(cell)!=2 or not isinstance(cell[0],str) or not isinstance(cell[1],list):
                raise ValueError('Invalid HybridQA cell')
            address=f'{cid}:cell:{i}:{j}'
            cells.append({'id':address,'row':i,'column':j,'raw_text':cell[0],'links':deepcopy(cell[1])})
            for wiki_id in cell[1]:linked.setdefault(wiki_id,[]).append(address)
    paragraphs=[]
    for name in ('title','intro','section_title','section_text'):
        value=table.get(name,'')
        if value:
            if not isinstance(value,str):raise ValueError('Unexpected table metadata type')
            paragraphs.append({'id':f'{cid}:metadata:{name}','source_uid':name,'kind':'table_metadata',
                'order':len(paragraphs),'text':value})
    missing=[]
    for wiki_id,addresses in linked.items():
        text=passages.get(wiki_id)
        if not isinstance(text,str) or not text.strip():missing.append(wiki_id);continue
        paragraphs.append({'id':f'{cid}:passage:{digest(wiki_id)[:20]}','source_uid':wiki_id,
            'wiki_id':wiki_id,'kind':'linked_passage','linked_cells':addresses,
            'order':len(paragraphs),'text':text})
    if missing:raise ValueError('Missing linked source passages: '+repr(missing))
    source={'context_id':cid,'split':split,
        'table':{'uid':tid,'title':table['title'],'url':table['url'],'header_rows':[0],
                 'row_lengths':[len(row) for row in rows],'cells':cells},'paragraphs':paragraphs}
    return source


def adapt_question(question,source,sequence):
    qid=f"hybridqa:{source['split']}:{question['question_id']}"
    q={'id':qid,'source_uid':question['question_id'],'context_id':source['context_id'],
       'question':question['question'],'sequence':sequence}
    gold={'id':qid,'reference':{'kind':'hybridqa','answer_text':question['answer-text'],
                               'original_question_id':question['question_id']}}
    return q,gold


def sampled_source(source,sample_count=3):
    """Explicit header, first/middle/last rows, all accompanying original text.

    HybridQA already declares the header; do not guess it from numeric cells.
    The sample retains cell-to-page links for cross-source entity alignment.
    """
    if sample_count<1:raise ValueError('sample_count must be positive')
    by_row={}
    for c in source['table']['cells']:
        by_row.setdefault(c['row'],[]).append({'source_id':c['id'],'column':c['column'],
                                              'text':c['raw_text'],'links':deepcopy(c['links'])})
    data_rows=sorted(r for r in by_row if r not in source['table']['header_rows'])
    if len(data_rows)<=sample_count:chosen=data_rows
    elif sample_count==1:chosen=[data_rows[0]]
    else:chosen=[data_rows[round(i*(len(data_rows)-1)/(sample_count-1))] for i in range(sample_count)]
    return {'context_id':source['context_id'],'title':source['table']['title'],'url':source['table']['url'],
        'column_header_rows':[{'row':r,'cells':by_row[r]} for r in source['table']['header_rows']],
        'row_headers':[{'row':r,**c} for r in data_rows for c in by_row[r] if c['column']==0],
        'sample_rows':[{'row':r,'cells':by_row[r]} for r in chosen],
        'paragraphs':[{'source_id':p['id'],'text':p['text'],
            **({k:deepcopy(p[k]) for k in ('wiki_id','linked_cells') if k in p})} for p in source['paragraphs']],
        'sampling':{'policy':'explicit_header_first_middle_last_data_rows','selected_rows':chosen,
                    'total_data_rows':len(data_rows),'sample_count':len(chosen)}}


def official_metric_functions(path):
    """Load the author's four pure scoring functions without its CLI side effects.

    The file asserts command-line arguments at import time. Its metric bodies are
    compiled unmodified; no copy is written back into the original repository.
    """
    tree=ast.parse(Path(path).read_text(encoding='utf-8'))
    names={'normalize_answer','get_tokens','compute_exact','compute_f1'}
    functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
    if {n.name for n in functions}!=names:raise ValueError('Official HybridQA metric definitions changed')
    imports=ast.parse('import re\nimport string\nimport collections\n').body
    module=ast.Module(body=imports+functions,type_ignores=[])
    scope={};exec(compile(ast.fix_missing_locations(module),str(path),'exec'),scope)
    return {name:scope[name] for name in names}


def prediction_text(answer):
    if answer is None:return ''
    value=answer['value']
    if answer['kind']=='numeric':
        number=Decimal(str(value))
        if not number.is_finite():raise ValueError('Nonfinite numeric answer')
        return format(number,'f').rstrip('0').rstrip('.') if '.' in format(number,'f') else format(number,'f')
    if isinstance(value,list):
        def render(v):
            if isinstance(v,(int,float,Decimal)) and not isinstance(v,bool):
                number=Decimal(str(v))
                if not number.is_finite():raise ValueError('Nonfinite list answer')
                return format(number.normalize(),'f')
            return str(v)
        return ' '.join(render(v) for v in value)
    return str(value)


def score(trace,reference,metric):
    if reference['kind']!='hybridqa':raise ValueError('Wrong gold format')
    predicted=prediction_text(trace.get('answer'));gold=reference['answer_text']
    return {'em':float(metric['compute_exact'](gold,predicted)),
            'f1':float(metric['compute_f1'](gold,predicted)),
            'reference_kind':'hybridqa','answer':trace.get('answer'),
            'abstained':trace.get('abstained',False)}
