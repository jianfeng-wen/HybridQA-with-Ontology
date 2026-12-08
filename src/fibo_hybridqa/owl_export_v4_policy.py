"""OWL TBox export with equivalence/expressive restrictions, without Data Cube."""
from rdflib import Graph, Namespace, URIRef, BNode, Literal, RDF, RDFS, OWL, XSD
import json
from . import sequential_schema_v4 as s
from .owl_export_v5 import compatible


def export_schema(schema,path):
    g=Graph();g.bind('s',s.NS)
    g.add((URIRef(str(s.NS).rstrip('/')),RDF.type,OWL.Ontology))
    for annotation in (s.NS.sourceEvidence,s.NS.origin):g.add((annotation,RDF.type,OWL.AnnotationProperty))
    def describe(uri,element):
        g.add((uri,RDFS.label,Literal(element['label'])))
        g.add((uri,RDFS.comment,Literal(element['description'])))
        g.add((uri,s.NS.origin,Literal(element.get('origin','modeling_inference'))))
        for ev in element['evidence']:
            g.add((uri,s.NS.sourceEvidence,Literal(json.dumps(ev,ensure_ascii=False,sort_keys=True))))
    def axiom(subject,predicate,target,element):
        g.add((subject,predicate,target))
        node=BNode();g.add((node,RDF.type,OWL.Axiom))
        for key,value in [(OWL.annotatedSource,subject),(OWL.annotatedProperty,predicate),(OWL.annotatedTarget,target)]:
            g.add((node,key,value))
        describe(node,element)
    for c in schema['classes']:
        uri=s.NS[c['id']];g.add((uri,RDF.type,OWL.Class));describe(uri,c)
        for parent in c['parents']:axiom(uri,RDFS.subClassOf,s.NS[parent],c)
        for other in c.get('equivalent_classes',[]):axiom(uri,OWL.equivalentClass,s.NS[other],c)
    for group,typ in [('object_properties',OWL.ObjectProperty),('data_properties',OWL.DatatypeProperty)]:
        for p in schema[group]:
            uri=s.NS[p['id']];g.add((uri,RDF.type,typ));describe(uri,p)
            g.add((uri,RDFS.domain,s.NS[p['domain']]))
            g.add((uri,RDFS.range,s.NS[p['range']] if group=='object_properties' else XSD[p['datatype']]))
            for other in p.get('equivalent_properties',[]):axiom(uri,OWL.equivalentProperty,s.NS[other],p)
            for parent in p.get('superproperties',[]):axiom(uri,RDFS.subPropertyOf,s.NS[parent],p)
            for other in p.get('inverse_properties',[]):axiom(uri,OWL.inverseOf,s.NS[other],p)
    cardinalities={'min_cardinality':OWL.minCardinality,'max_cardinality':OWL.maxCardinality,'exact_cardinality':OWL.cardinality}
    for c in schema['constraints']:
        if c['kind']=='disjoint_classes':
            axiom(s.NS[c['class_id']],OWL.disjointWith,s.NS[c['other_class']],c)
            continue
        node=BNode();axiom(s.NS[c['class_id']],RDFS.subClassOf,node,c)
        g.add((node,RDF.type,OWL.Restriction));g.add((node,OWL.onProperty,s.NS[c['property_id']]))
        if c['kind'] in cardinalities:
            g.add((node,cardinalities[c['kind']],Literal(c['count'],datatype=XSD.nonNegativeInteger)))
        else:
            pred=OWL.someValuesFrom if c['kind']=='some_values_from' else OWL.allValuesFrom
            g.add((node,pred,s.NS[c['filler_class']]))
    compatible(g).serialize(path,format='xml');return g


def export_graph(schema,graph,path):
    from .graph_policy_v6 import enrich
    graph=enrich(schema,graph)
    s.export_graph(schema,graph,path)
    g=Graph().parse(path,format='turtle')
    addresses=sorted({v['source_id'].split(':cell:')[0].split(':paragraph:')[0]
                      for e in graph['entities'] for v in e['evidence']})
    instance_ns=Namespace(str(s.NS)+'instance/'+s.digest(addresses)[:16]+'/')
    for assertion in graph['class_assertions']:
        g.add((instance_ns[assertion['entity_id']],RDF.type,s.NS[assertion['class_id']]))
    compatible(g).serialize(path,format='turtle');return g
