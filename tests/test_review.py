import copy
import pytest
from fibo_hybridqa.review import fingerprint, validate_decision
from fibo_hybridqa.dependencies import document_url


def packet():
    p={"context":{"rows":[[{"id":"cell1"}]],"paragraphs":[]},"candidates":[{"iri":"https://x/Rate","kinds":["class"]}]}
    return {"packet_id":fingerprint(p),**p}


def decision(p):
    return {"packet_id":p["packet_id"],"decision":"approve_candidate","modeling_role":"class","selected_iri":"https://x/Rate","mapping_relation":"subclass_of","evidence_ids":["cell1"],"rationale":"Example review rationale","reviewer":"test"}


def test_review_validates_contract_not_semantic_truth():
    p=packet();d=decision(p)
    assert validate_decision(p,d)["status"] == "proposal_not_committed"
    assert validate_decision(p,d)["validation"] == "contract_valid_only"


@pytest.mark.parametrize("field,value",[("evidence_ids",["fake"]),("selected_iri","https://invented"),("modeling_role","indicator_instance"),("decision","pending"),("rationale","")])
def test_reject_invalid_decisions(field,value):
    p=packet();d=decision(p);d[field]=value
    with pytest.raises(ValueError):validate_decision(p,d)


def test_tampered_packet_and_wrong_relation():
    p=packet();d=decision(p);p["candidates"][0]["iri"]="https://changed"
    with pytest.raises(ValueError):validate_decision(p,d)
    p=packet();d=decision(p);d["mapping_relation"]="subproperty_of"
    with pytest.raises(ValueError):validate_decision(p,d)


def test_only_pinned_official_dependency_routes():
    assert document_url("https://www.omg.org/spec/Commons/AnnotationVocabulary/") == "https://www.omg.org/spec/Commons/20250801/AnnotationVocabulary.rdf"
    with pytest.raises(ValueError): document_url("https://unknown.invalid/document")
