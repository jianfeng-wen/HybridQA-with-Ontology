import importlib
from pathlib import Path
import pytest


def module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    return importlib.import_module('review_learned_schema_fibo')


def test_schema_query_uses_definition_and_endpoints_instead_of_unrelated_paragraphs(monkeypatch):
    m = module(monkeypatch)
    item = m.query_item({'label':'rate','description':'fixed interest rate','domain':'Note','datatype':'decimal'},
                        'data_property', {'Note':{'label':'debt note'}})
    text = item['evidence'][0]['quote']
    assert 'fixed interest rate' in text and 'debt note' in text and 'decimal' in text


def test_cross_kind_reference_requires_explicit_remodeling(monkeypatch):
    m = module(monkeypatch)
    packet = [{'schema_id':'rate','kind':'data_property','element':{'evidence':[{'source_id':'s'}]},
               'candidates':[{'iri':'urn:rate','kinds':['object_property']}]}]
    decision = {'schema_id':'rate','decision':'select_reference','selected_iri':'urn:rate',
                'mapping_relation':'exact_reference','source_evidence_ids':['s'],'reason':'rate link'}
    with pytest.raises(ValueError): m.validate({'decisions':[decision]},packet)
    decision['mapping_relation']='requires_remodeling'
    assert m.validate({'decisions':[decision]},packet)==[decision]


def test_shortlist_deduplicates_channels_and_marks_import_namespaces(monkeypatch):
    m = module(monkeypatch)
    a,b={'iri':'urn:a'},{'iri':'urn:b'}
    assert m.shortlist({'rrf':[a],'dense':[a]},{'rrf':[b],'dense':[b]})==[a,b]
    assert m.namespace('https://www.omg.org/spec/Commons/X')=='Commons'
    assert m.namespace('https://spec.edmcouncil.org/fibo/ontology/X')=='FIBO'
