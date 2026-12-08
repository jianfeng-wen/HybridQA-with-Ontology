from pathlib import Path
from copy import deepcopy
import json
import numpy as np
import pytest
from rdflib import Graph,Namespace,RDF,RDFS,OWL
from fibo_hybridqa import alignment_workbench as a


def test_multiview_does_not_lose_a_good_short_name_to_definition_context():
    # A target matches one name view exactly but not the long-definition view.
    scores=a.max_view_scores([[1,0],[0,1]],[0,0],[[1,0],[0,-1]], [0,1],1,2)
    assert scores.shape==(1,2) and scores[0,0]==1 and scores[0,1]==0


def test_rrf_keeps_channels_separate_and_reverse_backfill_explicit():
    terms=[{'iri':'A'},{'iri':'B'},{'iri':'C'}]
    rows=a.fuse([.9,.8,.1],[1,2,0],terms,[0,1,2],limit=1,extras=[2])
    assert len(rows)==2 and rows[1]['reverse_backfill'] is True
    assert set(rows[0]['channel_ranks'])=={'dense','bm25'}
    assert rows[0]['rrf_score']==pytest.approx(sum(1/(60+r) for r in rows[0]['channel_ranks'].values()))


@pytest.fixture
def workbench(tmp_path):
    local=Namespace(a.NS);target=Namespace('https://example.test/')
    lg=Graph();tg=Graph()
    for cls in ('Base','Specific'):lg.add((local[cls],RDF.type,OWL.Class))
    lg.add((local.Specific,RDFS.subClassOf,local.Base))
    for cls in ('Base','Range','Filler'):tg.add((target[cls],RDF.type,OWL.Class))
    tg.add((target.p,RDF.type,OWL.ObjectProperty));tg.add((target.p,RDFS.domain,target.Base));tg.add((target.p,RDFS.range,target.Range))
    tg.add((target.Filler,RDFS.subClassOf,target.Range))
    lg.serialize(tmp_path/'local.owl',format='xml');tg.serialize(tmp_path/'target.owl',format='xml')
    schema={'classes':[{'id':c,'label':c,'description':c,'evidence':[{'source_id':'source','quote':'source'}]} for c in ('Base','Specific')],
            'object_properties':[],'data_properties':[]}
    a.save(tmp_path/'schema.json',schema)
    terms=[{'iri':str(target[k]),'kinds':['object_property' if k=='p' else 'class'],
            'labels':[k],'definitions':[k],'parents':[],'domains':[],'ranges':[],'source_files':[str(tmp_path/'target.owl')]} for k in ('Base','Range','Filler','p')]
    a.save(tmp_path/'index.json',{'closure_complete':True,'terms':terms,'files':[{'path':str(tmp_path/'target.owl'),'sha256':a.sha(tmp_path/'target.owl')}]})
    a.save(tmp_path/'anchors.json',{'mappings':[]});(tmp_path/'.env').write_text('OPENAI_API_KEY=test-only-key\nOPENAI_MODEL=deepseek-test\n',encoding='utf-8')
    config={k:str(tmp_path/v) for k,v in {'schema':'schema.json','schema_owl':'local.owl','fibo_index':'index.json',
       'existing_vectors':'vectors','model_cache':'models','output':'output','env_file':'.env','anchors':'anchors.json'}.items()}
    config.update(max_tokens=100,top_k=10,rank_constant=60,channel_window=50)
    a.save(tmp_path/'config.json',config)
    return a.Workbench(tmp_path/'config.json'),target


def test_preflight_is_local_only_and_does_not_disclose_key(workbench,monkeypatch):
    w,_=workbench
    monkeypatch.setattr(a,'ModelClient',lambda *_:pytest.fail('preflight must not construct model client'))
    result=w.preflight()
    assert result['api_calls']==0 and 'test-only-key' not in json.dumps(result)


def test_cat_requires_approved_anchor_and_uses_actual_local_rdf(workbench):
    w,target=workbench
    assert w.detect_cat()==[]
    anchor={'source_id':'Base','target_iri':str(target.Base),'relation':'equivalent','approved':False}
    a.save(w.paths['anchors'],{'mappings':[anchor]})
    with pytest.raises(ValueError,match='approved'):w.detect_cat()
    anchor['approved']=True;a.save(w.paths['anchors'],{'mappings':[anchor]})
    rows=w.detect_cat()
    assert len(rows)==1 and rows[0]['source_id']=='Specific' and rows[0]['target_filler']==str(target.Filler)
    assert rows[0]['status']=='candidate_not_asserted'


def test_simple_review_rejects_unknown_iri_and_preserves_api_proposals(workbench,monkeypatch):
    w,target=workbench
    row={'schema_id':'Base','kind':'class','element':w.schema['classes'][0],
         'candidates':[{'term':{'iri':str(target.Base),'deprecated':False}}]}
    out=w.paths['output'];a.save(out/'candidates.json',[row])
    a.save(out/'retrieval_manifest.json',{'signature':{'inputs':w.input_hashes},'candidates_sha256':a.sha(out/'candidates.json')})
    calls=[]
    class Client:
        def __init__(self,env):self.env=env
        def close(self):calls.append('closed')
    monkeypatch.setattr(a,'ModelClient',Client)
    def invoke(client,prompt,payload,model,validator,cache):
        decision={'selected_iri':'invented','relation':'exact','reason_zh':'test','source_evidence_ids':['source'],'required_changes':[]}
        with pytest.raises(ValueError,match='Unknown'):validator(decision)
        decision['selected_iri']=str(target.Base)
        return validator(decision),'test-request'
    monkeypatch.setattr(a.protocol,'invoke',invoke)
    before=a.sha(w.paths['schema']);records=w.review_simple(limit=1)
    assert records[0]['approved'] is False and records[0]['request_key']=='test-request'
    assert a.sha(w.paths['schema'])==before and calls==['closed']
