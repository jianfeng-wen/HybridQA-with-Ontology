"""Executable OWL TBox export with property equivalence and local Data Cube."""
from rdflib import Graph, Namespace, URIRef, BNode, Literal, RDF, RDFS, OWL, XSD
from . import sequential_schema_v4 as s
from .schema_policy_v3 import QB, local_qb
from .owl_export_v5 import compatible


def export_schema(schema,path):
    g=Graph();g.bind('s',s.NS);g.bind('qb',QB)
    g.add((URIRef(str(s.NS).rstrip('/')),RDF.type,OWL.Ontology))
    # Union the supplied local vocabulary. Never emit remote owl:imports.
    for triple in local_qb():
        if triple[1]!=OWL.imports:g.add(triple)
    for c in schema['classes']:
        uri=s.NS[c['id']];g.add((uri,RDF.type,OWL.Class));g.add((uri,RDFS.label,Literal(c['label'])))
        for parent in c['parents']:g.add((uri,RDFS.subClassOf,s.NS[parent]))
        if c['qb_class']:g.add((uri,RDFS.subClassOf,QB[c['qb_class']]))
    for group,typ in [('object_properties',OWL.ObjectProperty),('data_properties',OWL.DatatypeProperty)]:
        for p in schema[group]:
            uri=s.NS[p['id']];g.add((uri,RDF.type,typ));g.add((uri,RDFS.label,Literal(p['label'])))
            g.add((uri,RDFS.domain,s.NS[p['domain']]))
            g.add((uri,RDFS.range,s.NS[p['range']] if group=='object_properties' else XSD[p['datatype']]))
            for other in p['equivalent_properties']:g.add((uri,OWL.equivalentProperty,s.NS[other]))
            if p['qb_role']:
                term={'measure':QB.MeasureProperty,'dimension':QB.DimensionProperty,'attribute':QB.AttributeProperty}[p['qb_role']]
                g.add((uri,RDF.type,term))
    cardinalities={'min_cardinality':OWL.minCardinality,'max_cardinality':OWL.maxCardinality,'exact_cardinality':OWL.cardinality}
    for c in schema['constraints']:
        if c['kind']=='disjoint_classes':
            g.add((s.NS[c['class_id']],OWL.disjointWith,s.NS[c['other_class']]))
            continue
        node=BNode();g.add((s.NS[c['class_id']],RDFS.subClassOf,node))
        g.add((node,RDF.type,OWL.Restriction));g.add((node,OWL.onProperty,s.NS[c['property_id']]))
        if c['kind'] in cardinalities:
            g.add((node,cardinalities[c['kind']],Literal(c['count'],datatype=XSD.nonNegativeInteger)))
        else:
            pred=OWL.someValuesFrom if c['kind']=='some_values_from' else OWL.allValuesFrom
            g.add((node,pred,s.NS[c['filler_class']]))
    compatible(g).serialize(path,format='xml');return g


def export_graph(schema,graph,path):
    # Ordinary instances arise ONLY from full-context Build, never Draft examples.
    s.export_graph(schema,graph,path)
    g=Graph().parse(path,format='turtle');g.bind('qb',QB)
    domain_observations={c['id'] for c in schema['classes'] if c.get('qb_class')=='Observation'}
    observations=[e for e in graph['entities'] if any(s.subclass(e['class_id'],cid,schema) for cid in domain_observations)]
    # One structure per concrete observation type, not one giant DSD spanning
    # every domain in the accumulated schema. No resources for sample rows.
    for class_id in sorted({e['class_id'] for e in observations}):
        uris=sorted(set(g.subjects(RDF.type,s.NS[class_id])),key=str)
        token=s.digest([class_id,[str(u) for u in uris]])[:20]
        dataset=URIRef(str(s.NS)+'dataset/'+token);dsd=URIRef(str(s.NS)+'structure/'+token)
        g.add((dataset,RDF.type,QB.DataSet));g.add((dataset,QB.structure,dsd));g.add((dsd,RDF.type,QB.DataStructureDefinition))
        for uri in uris:
            g.add((uri,RDF.type,QB.Observation));g.add((uri,QB.dataSet,dataset))
        for group in ('object_properties','data_properties'):
            for p in schema[group]:
                role=p.get('qb_role')
                if not role or not s.subclass(class_id,p['domain'],schema):continue
                component=BNode();g.add((dsd,QB.component,component))
                g.add((component,RDF.type,QB.ComponentSpecification))
                g.add((component,{'measure':QB.measure,'dimension':QB.dimension,'attribute':QB.attribute}[role],s.NS[p['id']]))
    compatible(g).serialize(path,format='turtle');return g
