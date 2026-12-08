import json
import pytest
from fibo_hybridqa.data import adapt_context, prepare
from fibo_hybridqa.ontology import build_index, search


def example():
    return {"table":{"uid":"t1","table":[["", "2019 %"],["Rate", "2.9"]]}, "paragraphs":[{"uid":"p1","order":1,"text":"Unit is percent."}], "questions":[{"uid":"q1","question":"Rate?","answer":2.9,"derivation":"secret","rel_paragraphs":[1],"answer_from":"table-text","scale":"percent"}]}


def test_source_roundtrip_and_gold_isolation():
    raw = example()
    source, questions, gold = adapt_context(raw, "train")
    assert source["table"]["cells"][3]["raw_text"] == "2.9"
    assert source["table"]["cells"][3]["row"] == 1
    assert source["paragraphs"][0]["text"] == raw["paragraphs"][0]["text"]
    assert "secret" not in json.dumps([source, questions])
    assert "answer_from" not in json.dumps([source, questions])
    assert gold[0]["annotations"]["answer"] == 2.9
    assert adapt_context(raw,"dev")[0]["context_id"] != source["context_id"]


def test_prepare_manifest_and_refuse_overwrite(tmp_path):
    (tmp_path/"tatqa_dataset_train.json").write_text(json.dumps([example()]))
    report = prepare(tmp_path,tmp_path/"out")
    assert report["counts"]["cells"] == 4
    with pytest.raises(FileExistsError): prepare(tmp_path,tmp_path/"out")
    with pytest.raises(ValueError): prepare(tmp_path,tmp_path/"other",limit=0)


def test_offline_closure_and_search(tmp_path):
    rdf = '''<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:owl="http://www.w3.org/2002/07/owl#" xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"><owl:Ontology rdf:about="https://test/"><owl:imports rdf:resource="https://missing.invalid/"/></owl:Ontology><owl:Class rdf:about="https://test/Revenue"><rdfs:label>Revenue</rdfs:label></owl:Class></rdf:RDF>'''
    (tmp_path/"entry.rdf").write_text(rdf)
    out=tmp_path/"index.json"
    report=build_index(tmp_path,"entry.rdf",out)
    assert not report["closure_complete"]
    assert report["unresolved_imports"] == ["https://missing.invalid/"]
    assert search(out,"revenue")[0]["iri"] == "https://test/Revenue"
    with pytest.raises(ValueError): search(out,"")
