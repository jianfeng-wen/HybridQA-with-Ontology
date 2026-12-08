"""OWL2/HermiT export of day-precision dates without inventing timestamps.

JSON/runtime retain datatype=date and Python calendar validation. OWL uses an
ISO-date lexical string restriction; HermiT does not reason over calendar order.
"""
from rdflib import Graph,URIRef,BNode,Literal,RDF,RDFS,OWL,XSD
from rdflib.collection import Collection
from . import sequential_schema_v4 as s

DATE=URIRef(str(s.NS)+'ISOCalendarDateLexical')
ORIGINAL=URIRef(str(s.NS)+'sourceDatatype')


def compatible(graph):
    needed=False
    for subject,predicate,value in list(graph):
        if predicate==RDFS.range and value==XSD.date:
            graph.remove((subject,predicate,value));graph.add((subject,predicate,DATE))
            graph.add((subject,ORIGINAL,Literal('xsd:date (calendar validated by source/runtime)')));needed=True
        elif isinstance(value,Literal) and value.datatype==XSD.date:
            graph.remove((subject,predicate,value));graph.add((subject,predicate,Literal(str(value),datatype=XSD.string)));needed=True
    if needed:
        graph.add((ORIGINAL,RDF.type,OWL.AnnotationProperty))
        graph.add((DATE,RDF.type,RDFS.Datatype));restriction=BNode();facets=BNode();pattern=BNode()
        graph.add((DATE,OWL.equivalentClass,restriction));graph.add((restriction,RDF.type,RDFS.Datatype))
        graph.add((restriction,OWL.onDatatype,XSD.string));graph.add((restriction,OWL.withRestrictions,facets))
        Collection(graph,facets,[pattern]);graph.add((pattern,XSD.pattern,Literal('[0-9]{4}-[0-9]{2}-[0-9]{2}')))
        graph.add((DATE,RDFS.comment,Literal('Day-precision ISO date lexical form; real calendar validity checked in JSON/runtime; no calendar arithmetic inferred here.')))
    return graph


def export_schema(schema,path):
    graph=compatible(s.export_schema(schema,path));graph.serialize(path,format='xml');return graph


def export_graph(schema,graph,path):
    # Original exporter writes Turtle; preserve that artifact format.
    s.export_graph(schema,graph,path)
    rdf=Graph().parse(path,format='turtle');compatible(rdf).serialize(path,format='turtle');return rdf
