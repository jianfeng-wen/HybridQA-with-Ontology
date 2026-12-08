import pytest
from fibo_hybridqa.schema_workflow import validate_decisions,schema_draft,export_owl
from rdflib import RDF,OWL


def concept():
    return {'concept_id':'c1','label':'Revenue','semantic_role':'metric','evidence':[{'source_id':'cell1','quote':'Revenue'}],'candidates':[{'iri':'https://candidate/Revenue','kinds':['class']}]}


def decision():
    return {'concept_id':'c1','decision':'select_reference','selected_iri':'https://candidate/Revenue','rationale':'Definition matches subject matter, no equivalence asserted','source_evidence_ids':['cell1']}


def test_candidate_decision_complete_grounded_and_allowlisted():
    d=decision();assert validate_decisions({'decisions':[d]},[concept()])
    d['selected_iri']='https://invented'
    with pytest.raises(ValueError):validate_decisions({'decisions':[d]},[concept()])
    with pytest.raises(ValueError):validate_decisions({'decisions':[]},[concept()])
    d=decision();d['source_evidence_ids']=['invented']
    with pytest.raises(ValueError):validate_decisions({'decisions':[d]},[concept()])


def test_unresolved_reference_not_materialized(tmp_path):
    c=concept();d=decision();d.update(decision='uncertain',selected_iri=None)
    s=schema_draft([c],[d],'https://test/task/')
    assert len(s['unresolved'])==1
    g=export_owl(s,tmp_path/'task.owl')
    assert not list(g.triples((None,OWL.equivalentClass,None)))
    assert not list(g.triples((None,OWL.sameAs,None)))
    assert not list(g.triples((None,OWL.imports,None)))


def test_metric_vocabulary_entry_is_not_new_class(tmp_path):
    s=schema_draft([concept()],[decision()],'https://test/task/')
    assert s['vocabulary'][0]['type']=='MetricDefinition'
    g=export_owl(s,tmp_path/'task.owl')
    from rdflib import URIRef
    node=URIRef('https://test/task/vocabulary/c1')
    assert (node,RDF.type,OWL.NamedIndividual) in g
    assert (node,RDF.type,OWL.Class) not in g



def test_concepts_do_not_merge_identity_across_contexts(tmp_path):
    import json
    from fibo_hybridqa.schema_workflow import build_concepts
    index=tmp_path/'index.json'
    index.write_text(json.dumps({'closure_complete':True,'terms':[]}))
    def record(cid):
        return {'context_id':cid,'source':{'paragraphs':[]},'result':{'mentions':[{'semantic_role':'subject','label':'The Group','evidence':[{'source_id':cid+':p1','quote':'The Group'}],'interpretation_reason':'Local reporting actor'}]}}
    terms=build_concepts([record('a'),record('b')],index)
    assert len(terms)==2 and terms[0]['concept_id']!=terms[1]['concept_id']


def test_product_context_asset_claim_downgraded_in_draft(tmp_path):
    import json
    from fibo_hybridqa.schema_workflow import build_concepts
    index=tmp_path/'index.json';index.write_text(json.dumps({'closure_complete':True,'terms':[]}))
    records=[{'context_id':'a','source':{'paragraphs':[{'text':'Our product categories are:'}]},'result':{'mentions':[{'semantic_role':'asset_category','label':'Cheese','evidence':[{'source_id':'cell','quote':'Cheese'}],'interpretation_reason':'Category label'}]}}]
    terms=build_concepts(records,index)
    assert terms[0]['review_flags']
    schema=schema_draft(terms,[],'https://test/')
    assert schema['vocabulary'][0]['type']=='CategoryDefinition'
    assert schema['vocabulary'][0]['review_flags']
