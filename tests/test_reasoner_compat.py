from pathlib import Path
import runpy
import pytest
from rdflib import Graph,Namespace,BNode,RDF,RDFS,OWL,Literal,URIRef
from rdflib.collection import Collection
from fibo_hybridqa.reasoner_compat import compile_plain_text_union,LANG_STRING,PLAIN_LITERAL

N=Namespace('https://test/compat/')


def example():
    g=Graph();g.add((N.ontology,RDF.type,OWL.Ontology))
    expr=BNode();head=BNode()
    g.add((N.Text,RDF.type,RDFS.Datatype));g.add((LANG_STRING,RDF.type,RDFS.Datatype))
    g.add((N.Text,OWL.equivalentClass,expr));g.add((expr,RDF.type,RDFS.Datatype));g.add((expr,OWL.unionOf,head))
    Collection(g,head,[URIRef('http://www.w3.org/2001/XMLSchema#string'),LANG_STRING])
    g.add((N.value,RDF.type,OWL.DatatypeProperty));g.add((N.value,RDFS.range,N.Text))
    g.add((N.subject,RDF.type,OWL.NamedIndividual))
    return g


def test_exact_union_only_and_source_immutable():
    g=example();g.add((N.subject,N.value,Literal('公司',lang='zh')))
    before=set(g)
    compiled,audit=compile_plain_text_union(g)
    assert set(g)==before and audit['count']==1 and audit['ignored_axioms'] is False
    assert (N.Text,OWL.equivalentClass,PLAIN_LITERAL) in compiled
    assert (N.subject,N.value,Literal('公司',lang='zh')) in compiled
    assert not list(compiled.triples((None,None,LANG_STRING)))


def test_unsupported_standalone_type_fails_closed():
    g=example();g.add((N.other,RDFS.range,LANG_STRING))
    with pytest.raises(ValueError,match='Remaining unsupported'):compile_plain_text_union(g)


@pytest.mark.parametrize('values,functional,expected',[
    ([Literal('plain'),Literal('company',lang='en'),Literal('公司',lang='zh')],False,True),
    ([Literal(12)],False,False),
    ([Literal('same',lang='en'),Literal('same',lang='fr')],True,False),
    ([Literal('same'),Literal('same',lang='en')],True,False)
])
def test_real_hermit_text_semantics(tmp_path,values,functional,expected):
    g=example()
    if functional:g.add((N.value,RDF.type,OWL.FunctionalProperty))
    for value in values:g.add((N.subject,N.value,value))
    compiled,_=compile_plain_text_union(g)
    path=tmp_path/'fixture.owl';compiled.serialize(path,format='xml')
    root=Path(__file__).resolve().parents[1]
    reason=runpy.run_path(str(root/'scripts/validate_schema_pilot.py'))['reason']
    report=reason(path)
    assert report['consistent'] is expected, report



def test_bounded_consistency_report_never_treats_timeout_as_success(tmp_path):
    import subprocess
    from unittest.mock import patch
    root=Path(__file__).resolve().parents[1]
    check=runpy.run_path(str(root/'scripts/validate_schema_pilot.py'))['reason_consistency']
    with patch('subprocess.run',side_effect=subprocess.TimeoutExpired('java',1)):
        report=check(tmp_path/'any.owl',timeout=1)
    assert report['status']=='timeout' and report['consistent'] is None
    with patch('subprocess.run',return_value=subprocess.CompletedProcess([],0,b'',b'')):
        report=check(tmp_path/'any.owl')
    assert report['status']=='execution_error' and report['consistent'] is None
