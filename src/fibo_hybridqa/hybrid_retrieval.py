"""Typed BM25 + name + dense candidate retrieval; no alignment assertions."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import numpy as np
from rapidfuzz.fuzz import WRatio

MODEL='BAAI/bge-small-en-v1.5'
STOP=set('a an the of to for in on at and or is are was were be been being has have had by with as that which this these those using used via from it its some'.split())


def normalize(text):
    text=text.casefold()
    for a,b in [('amortisation','amortization'),('organisation','organization'),('licences','licenses'),('licence','license')]:text=text.replace(a,b)
    words=re.findall(r'[a-z]+|\d+',text)
    return [w[:-3]+'y' if len(w)>5 and w.endswith('ies') else w[:-1] if len(w)>4 and w.endswith('s') and not w.endswith('ss') else w for w in words if w not in STOP]


def route(item):
    role=item.get('semantic_role','unknown')
    explicit=item.get('target_kind')
    if explicit and explicit not in {'class','object_property','data_property'}:raise ValueError('Invalid target kind')
    kind=explicit or 'class'
    task='class_mapping'
    hints=[]
    if role=='subject':
        task='type_assignment';hints=['organization reporting entity business unit']
    elif role=='metric':task='metric_reference'
    elif role=='unit':
        task='unit_model_reference'
        if '%' in item['label'] or 'percent' in item['label'].casefold():hints=['percentage ratio fraction of one hundred']
        elif any(x in item['label'].casefold() for x in ['$','dollar','currency','eur','gbp']):hints=['currency medium of exchange']
    elif role in {'accounting_policy','measurement_basis','asset_attribute','scope'}:task='decomposition_or_related_reference'
    if explicit in {'object_property','data_property'}:task='property_mapping'
    caution=[]
    if role=='subject':caution.append('A type candidate is not an identity or equivalent-class mapping')
    if item.get('review_flags'):
        caution.append('Semantic role unresolved; generic category candidates only')
        task='category_type_review';hints=['commercial product category']
    if '$' in item['label']:caution.append('Currency symbol does not identify a particular currency')
    return {'task':task,'target_kind':kind,'query_hints':hints,'cautions':caution,'mapping_status':'candidates_only'}


def document(term,lookup):
    local=re.sub(r'([a-z])([A-Z])',r'\1 \2',term['iri'].rstrip('/').rsplit('/',1)[-1].rsplit('#',1)[-1])
    parents=[label for p in term.get('parents',[]) for label in lookup.get(p,{}).get('labels',[])]
    return 'Name: '+ '; '.join(term.get('labels',[])+[local])+'. Type: '+', '.join(term.get('kinds',[]))+'. Definition: '+'; '.join(term.get('definitions',[]))[:1800]+'. Parents: '+'; '.join(parents)+'. Domain: '+'; '.join(term.get('domains',[]))+'. Range: '+'; '.join(term.get('ranges',[]))


def build_vectors(index,output,model_cache):
    from fastembed import TextEmbedding
    raw=Path(index).read_bytes();data=json.loads(raw)
    if not data.get('closure_complete'):raise ValueError('Complete local ontology index required')
    terms=data['terms'];lookup={t['iri']:t for t in terms};docs=[document(t,lookup) for t in terms]
    out=Path(output);out.mkdir(parents=True,exist_ok=True)
    model=TextEmbedding(model_name=MODEL,cache_dir=str(model_cache),threads=2)
    matrix=np.asarray(list(model.passage_embed(docs,batch_size=32)),dtype=np.float32)
    matrix/=np.maximum(np.linalg.norm(matrix,axis=1,keepdims=True),1e-12)
    np.save(out/'vectors.npy',matrix,allow_pickle=False)
    metadata={'model':MODEL,'index_sha256':hashlib.sha256(raw).hexdigest(),'documents_sha256':hashlib.sha256(json.dumps(docs,ensure_ascii=False).encode()).hexdigest(),'rows':len(terms),'dimensions':int(matrix.shape[1]),'iris':[t['iri'] for t in terms],'document_format':'label-definition-parent-domain-range-v1','status':'candidate retrieval only','vectors_sha256':hashlib.sha256((out/'vectors.npy').read_bytes()).hexdigest()}
    (out/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    return {k:v for k,v in metadata.items() if k!='iris'}


class HybridRetriever:
    def __init__(self,index,vectors,model_cache,embedder=None):
        raw=Path(index).read_bytes();data=json.loads(raw)
        if not data.get('closure_complete'):raise ValueError('Complete ontology index required')
        self.terms=data['terms'];lookup={t['iri']:t for t in self.terms}
        self.docs=[document(t,lookup) for t in self.terms]
        metadata=json.loads((Path(vectors)/'metadata.json').read_text(encoding='utf-8'))
        if metadata['index_sha256']!=hashlib.sha256(raw).hexdigest() or metadata['iris']!=[t['iri'] for t in self.terms]:raise ValueError('Vector index does not match ontology index')
        if metadata.get('model')!=MODEL:raise ValueError('Unexpected embedding model')
        if metadata['documents_sha256']!=hashlib.sha256(json.dumps(self.docs,ensure_ascii=False).encode()).hexdigest():raise ValueError('Vector document version mismatch')
        if metadata.get('vectors_sha256')!=hashlib.sha256((Path(vectors)/'vectors.npy').read_bytes()).hexdigest():raise ValueError('Vector checksum mismatch')
        self.matrix=np.load(Path(vectors)/'vectors.npy',allow_pickle=False)
        if self.matrix.shape!=(len(self.terms),metadata['dimensions']) or not np.isfinite(self.matrix).all():raise ValueError('Invalid vector matrix')
        self.counts=[Counter(normalize(d)) for d in self.docs]
        self.lengths=np.array([sum(c.values()) for c in self.counts]);self.avg=max(float(self.lengths.mean()),1)
        df=Counter(w for c in self.counts for w in c)
        self.idf={w:math.log(1+(len(self.terms)-n+.5)/(n+.5)) for w,n in df.items()}
        if embedder is None:
            from fastembed import TextEmbedding
            embedder=TextEmbedding(model_name=MODEL,cache_dir=str(model_cache),threads=2)
        self.embedder=embedder

    def retrieve(self,item,limit=20):
        if limit<1:raise ValueError('limit must be positive')
        routing=route(item)
        allowed=[i for i,t in enumerate(self.terms) if routing['target_kind'] in t['kinds']]
        if not allowed:return {'routing':routing,'candidates':[]}
        base=item['label']
        # Context is for disambiguation; quoted original sentences are preferred over model reasons.
        context=' '.join(e['quote'] for e in item.get('evidence',[]))[:900]
        variants=[base]+routing['query_hints']
        dense_query=base+'. '+context+'. '+' '.join(routing['query_hints'])
        vector=np.asarray(next(self.embedder.query_embed(dense_query)),dtype=np.float32)
        if vector.shape!=(self.matrix.shape[1],) or not np.isfinite(vector).all():raise ValueError('Invalid query embedding')
        vector/=max(float(np.linalg.norm(vector)),1e-12)
        dense=self.matrix@vector
        bm25=np.zeros(len(self.terms));names=np.zeros(len(self.terms))
        for query in variants:
            for i in allowed:
                score=0
                for word in set(normalize(query)):
                    tf=self.counts[i][word]
                    if tf:score+=self.idf.get(word,0)*tf*2.5/(tf+1.5*(1-.75+.75*self.lengths[i]/self.avg))
                bm25[i]=max(bm25[i],score)
                texts=self.terms[i]['labels']
                names[i]=max(names[i],max((WRatio(' '.join(normalize(query)),' '.join(normalize(t))) for t in texts),default=0))
        channels={
            'bm25':sorted([i for i in allowed if bm25[i]>0],key=lambda i:(-bm25[i],self.terms[i]['iri']))[:50],
            'dense':sorted(allowed,key=lambda i:(-dense[i],self.terms[i]['iri']))[:50],
            'name':sorted([i for i in allowed if names[i]>=65],key=lambda i:(-names[i],self.terms[i]['iri']))[:50]}
        fused={};ranks={}
        for channel,order in channels.items():
            for rank,i in enumerate(order,1):
                fused[i]=fused.get(i,0)+1/(60+rank)
                ranks.setdefault(i,{})[channel]=rank
        # Preserve exact normalized label anchors; broad contextual channels must not evict them.
        exact={i for i in allowed if any(normalize(base)==normalize(label) and bool(normalize(base)) for label in self.terms[i]['labels'])}
        for i in exact:fused.setdefault(i,0);ranks.setdefault(i,{})['exact_label']=1
        selected=sorted(fused,key=lambda i:(i not in exact,-fused[i],self.terms[i]['iri']))[:limit]
        return {'routing':routing,'query_variants':variants,'candidates':[{**self.terms[i],'rrf_score':round(fused[i],6),'channel_ranks':ranks[i],'bm25_score':round(float(bm25[i]),4),'dense_cosine':round(float(dense[i]),4),'name_score':round(float(names[i]),2),'review_status':'pending'} for i in selected]}
