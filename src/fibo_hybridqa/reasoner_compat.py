"""Guarded RDF 1.1 / OWL 2 plain-text datatype compilation for reasoning copies.

W3C rdf:PlainLiteral's value space is strings plus language-tagged strings.
Thus the exact datatype union xsd:string | rdf:langString can be expressed
as rdf:PlainLiteral. Never replace langString alone with xsd:string or ignore it.
"""
from rdflib import Graph,URIRef,BNode,RDF,RDFS,OWL,XSD
from rdflib.collection import Collection

LANG_STRING=URIRef(str(RDF)+'langString')
PLAIN_LITERAL=URIRef(str(RDF)+'PlainLiteral')
SOURCES=['https://www.w3.org/TR/rdf-plain-literal/#Syntax_for_rdf:PlainLiteral_Literals','https://www.w3.org/TR/rdf11-concepts/#section-Graph-Literal']


def compile_plain_text_union(graph):
    result=Graph()
    for prefix,ns in graph.namespaces():result.bind(prefix,ns)
    for triple in graph:result.add(triple)
    audit=[]
    for expr,head in list(graph.subject_objects(OWL.unionOf)):
        operands=list(Collection(graph,head))
        if len(operands)!=2 or set(operands)!={XSD.string,LANG_STRING}:continue
        # Fail closed if another shape uses shared list nodes or expression annotations.
        if not isinstance(expr,BNode):raise ValueError('Expected anonymous datatype union')
        outgoing=set(graph.predicate_objects(expr))
        if outgoing-{(RDF.type,RDFS.Datatype),(OWL.unionOf,head)}:raise ValueError('Unexpected datatype-expression triples')
        incoming=list(graph.subject_predicates(expr))
        if not incoming or any(p!=OWL.equivalentClass for _,p in incoming):raise ValueError('Unsupported datatype-union reference')
        nodes=[];node=head;previous=None
        while node!=RDF.nil:
            if node in nodes or not isinstance(node,BNode):raise ValueError('Invalid datatype list')
            expected_in={(expr,OWL.unionOf)} if previous is None else {(previous,RDF.rest)}
            if set(graph.subject_predicates(node))!=expected_in:raise ValueError('Shared datatype-list node')
            if set(graph.predicates(node))-{RDF.first,RDF.rest}:raise ValueError('Annotated datatype-list node')
            nodes.append(node);previous=node;node=graph.value(node,RDF.rest)
            if node is None:raise ValueError('Incomplete datatype list')
        for owner,predicate in incoming:
            result.remove((owner,predicate,expr));result.add((owner,predicate,PLAIN_LITERAL))
        result.remove((expr,None,None))
        for node in nodes:result.remove((node,None,None))
        audit.append({'owners':[str(x[0]) for x in incoming],'from':'DataUnionOf(xsd:string rdf:langString)','to':'rdf:PlainLiteral','rule':'w3c-plain-text-union-v1','language_tagged_literals_preserved':True})
    # Explicit other uses of langString must not be silently accepted.
    if list(result.triples((None,None,LANG_STRING))):raise ValueError('Remaining unsupported explicit langString usage; manual inspection required')
    return result,{'transformations':audit,'count':len(audit),'ignored_axioms':False,'original_graph_mutated':False,'references':SOURCES}
