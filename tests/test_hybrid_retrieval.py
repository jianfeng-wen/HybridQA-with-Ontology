import hashlib
import json
import numpy as np
import pytest
from fibo_hybridqa.hybrid_retrieval import route,normalize,document,HybridRetriever,MODEL


def test_routing_does_not_conflate_instance_identity_and_type():
    assert route({'label':'ACME','semantic_role':'subject'})['task']=='type_assignment'
    assert route({'label':'denomination','semantic_role':'other','target_kind':'object_property'})['target_kind']=='object_property'
    assert route({'label':'cost less impairment','semantic_role':'measurement_basis'})['task']=='decomposition_or_related_reference'
    assert route({'label':'$','semantic_role':'unit'})['cautions']


def test_spelling_and_stop_words():
    assert normalize('Amortisation')==normalize('amortization')
    assert normalize('licences')==normalize('licenses')
    assert not normalize('is calculated via methodology')==normalize('is elected by')
    assert 'is' not in normalize('is elected by')


def fixture(tmp_path):
    terms=[{'iri':'https://x/Currency','labels':['currency'],'definitions':['medium of exchange'],'kinds':['class']},{'iri':'https://x/Percentage','labels':['percentage'],'definitions':['ratio out of 100'],'kinds':['class']},{'iri':'https://x/hasCurrency','labels':['has currency'],'definitions':['denomination relationship'],'kinds':['object_property']}]
    p=tmp_path/'index.json';p.write_text(json.dumps({'closure_complete':True,'terms':terms}))
    vec=tmp_path/'vectors';vec.mkdir();np.save(vec/'vectors.npy',np.array([[1,0],[0,1],[1,0]],dtype=np.float32))
    docs=[document(t,{t['iri']:t for t in terms}) for t in terms]
    metadata={'model':MODEL,'index_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'documents_sha256':hashlib.sha256(json.dumps(docs,ensure_ascii=False).encode()).hexdigest(),'vectors_sha256':hashlib.sha256((vec/'vectors.npy').read_bytes()).hexdigest(),'dimensions':2,'iris':[t['iri'] for t in terms]}
    (vec/'metadata.json').write_text(json.dumps(metadata))
    return p,vec


class Embedder:
    def query_embed(self,text):yield np.array([1.,0.],dtype=np.float32)


def test_kind_filter_applies_before_fusion(tmp_path):
    p,v=fixture(tmp_path);r=HybridRetriever(p,v,tmp_path,Embedder())
    out=r.retrieve({'label':'currency','semantic_role':'unit'},20)
    assert out['candidates'][0]['iri']=='https://x/Currency'
    assert all('class' in c['kinds'] for c in out['candidates'])
    assert 'bm25' in out['candidates'][0]['channel_ranks']
    props=r.retrieve({'label':'currency','semantic_role':'other','target_kind':'object_property'},20)
    assert len(props['candidates'])==1 and props['candidates'][0]['iri']=='https://x/hasCurrency'
    assert all(c['review_status']=='pending' for c in out['candidates'])


def test_vector_cache_mismatch_fails_closed(tmp_path):
    p,v=fixture(tmp_path);p.write_text(p.read_text()+' ')
    with pytest.raises(ValueError,match='does not match'):HybridRetriever(p,v,tmp_path,Embedder())



def test_normalized_exact_label_anchor_survives_context_fusion(tmp_path):
    p,v=fixture(tmp_path);r=HybridRetriever(p,v,tmp_path,Embedder())
    out=r.retrieve({'label':'percentages','semantic_role':'unit','evidence':[{'quote':'currency currency medium of exchange'}]},1)
    assert out['candidates'][0]['iri']=='https://x/Percentage'
    assert out['candidates'][0]['channel_ranks']['exact_label']==1
