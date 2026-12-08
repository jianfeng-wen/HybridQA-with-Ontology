"""Two-channel post-hoc retrieval for learned v4 schema; no ontology edits."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import numpy as np
from fibo_hybridqa.hybrid_retrieval import HybridRetriever,MODEL,normalize

ROOT=Path(__file__).resolve().parents[1]
GROUPS={'classes':'class','object_properties':'object_property','data_properties':'data_property'}


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
def namespace(iri):
    return 'FIBO' if '/fibo/ontology/' in iri else 'Commons' if '/spec/Commons/' in iri else 'other_import'


def query_text(e,kind,classes):
    parts=[e['label'],e['description']]
    if kind=='class':parts+=['Parent: '+classes[p]['label'] for p in e.get('parents',[])]
    else:
        parts.append('Domain: '+classes[e['domain']]['label'])
        parts.append('Range: '+(classes[e['range']]['label'] if kind=='object_property' else e['datatype']))
    return '. '.join(parts)


def ranked(retriever,dense,bm25,kinds,limit=10):
    allowed=[i for i,t in enumerate(retriever.terms) if set(t['kinds'])&set(kinds)]
    order=lambda values,indices:sorted(indices,key=lambda i:(-float(values[i]),retriever.terms[i]['iri']))
    orders={'dense':order(dense,allowed),'bm25':order(bm25,[i for i in allowed if bm25[i]>0])}
    ranks={}
    for channel,indices in orders.items():
        for rank,i in enumerate(indices[:50],1):ranks.setdefault(i,{})[channel]=rank
    fused={i:sum(1/(60+r) for r in values.values()) for i,values in ranks.items()}
    def candidate(i):
        return {**retriever.terms[i],'namespace':namespace(retriever.terms[i]['iri']),
            'dense_cosine':float(dense[i]),'bm25_score':float(bm25[i]),
            'rrf_score':fused.get(i,0),'channel_ranks':ranks.get(i,{}),'review_status':'pending'}
    return {**{k:[candidate(i) for i in v[:limit]] for k,v in orders.items()},
            'rrf':[candidate(i) for i in sorted(fused,key=lambda i:(-fused[i],retriever.terms[i]['iri']))[:limit]]}


def run(schema_path,output):
    index=ROOT/'outputs/fibo_index_complete.json';vectors=ROOT/'outputs/hybrid_vectors'
    schema=json.loads(schema_path.read_text(encoding='utf-8'));before=sha(schema_path)
    retriever=HybridRetriever(index,vectors,ROOT/'data/models')
    classes={c['id']:c for c in schema['classes']}
    elements=[(kind,e) for group,kind in GROUPS.items() for e in schema[group]]
    queries=[query_text(e,kind,classes) for kind,e in elements]
    matrix=np.asarray(list(retriever.embedder.query_embed(queries)),dtype=np.float32)
    norms=np.linalg.norm(matrix,axis=1,keepdims=True)
    if matrix.shape!=(len(elements),retriever.matrix.shape[1]) or not np.isfinite(matrix).all() or (norms<1e-12).any():
        raise ValueError('Invalid query embeddings')
    matrix/=norms;rows=[];bm25_matrix=[]
    for n,((kind,e),query,vector) in enumerate(zip(elements,queries,matrix)):
        dense=retriever.matrix@vector;bm25=np.zeros(len(retriever.terms))
        for word in set(normalize(query)):
            tf=np.asarray([c[word] for c in retriever.counts],dtype=np.float64)
            bm25+=retriever.idf.get(word,0)*tf*2.5/(tf+1.5*(1-.75+.75*retriever.lengths/retriever.avg))
        bm25_matrix.append(bm25)
        rows.append({'schema_id':e['id'],'kind':kind,'element':e,'query_text':query,
            'primary':ranked(retriever,dense,bm25,[kind]),
            'alternative_kinds':ranked(retriever,dense,bm25,[k for k in GROUPS.values() if k!=kind])})
        print(str(n+1)+'/'+str(len(elements))+' '+e['id'],flush=True)
    if sha(schema_path)!=before:raise RuntimeError('Source schema changed')
    output.mkdir(parents=True,exist_ok=True)
    save(output/'candidates.json',rows)
    save(output/'queries.json',[{'row':i,'schema_id':e['id'],'kind':k,'query_text':queries[i]} for i,(k,e) in enumerate(elements)])
    np.save(output/'query_vectors.npy',matrix,allow_pickle=False)
    np.savez_compressed(output/'scores.npz',dense=matrix@retriever.matrix.T,bm25=np.asarray(bm25_matrix))
    save(output/'manifest.json',{'schema_path':str(schema_path.resolve()),'schema_sha256':before,
        'index_sha256':sha(index),'vector_metadata_sha256':sha(vectors/'metadata.json'),
        'model':MODEL,'query_shape':list(matrix.shape),'schema_elements':len(rows),
        'counts_by_kind':dict(Counter(k for k,e in elements)),
        'indexed_terms':len(retriever.terms),'index_entry':json.loads(index.read_text(encoding='utf-8'))['entry'],
        'counts_index_by_namespace':dict(Counter(namespace(t['iri']) for t in retriever.terms)),
        'channels':['dense','bm25'],'name_similarity_used':False,'rank_constant':60,'channel_window':50,
        'bm25':{'k1':1.5,'b':.75,'query_term_frequency':'unique_terms'},
        'scopes':{'primary':'same modeling kind','alternative_kinds':'other kinds, requires remodeling'},
        'query_format':'label + description + parent/domain/range labels; no hand-picked synonym expansion',
        'query_vectors_sha256':sha(output/'query_vectors.npy'),'scores_sha256':sha(output/'scores.npz'),
        'ontology_modified':False,'constraints_retrieved':False,
        'review_status':'retrieval completed; semantic review separate'})


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--schema',type=Path,default=ROOT/'outputs/function_pipeline_v4_contract_pilot/schema_final.json')
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/v4_fibo_embedding_bm25')
    args=parser.parse_args();run(args.schema,args.output)
