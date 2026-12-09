"""Detect lost participant attribution on shared objects with time qualifiers."""
import re


def qualifier_collisions(schema, graph, functions=()):
    props = {p['id']: p for p in schema['data_properties'] if re.search(
        r'year|date|period|time', p['id']+' '+p.get('semantic_role',''), re.I)}
    projected = {name for fn in functions if fn.get('answer_ready', True) for step in fn['steps']
                 for name in (step['arguments'].get('property_names', []) if step['operator']=='project_properties'
                              else [step['arguments'].get('field')] if step['operator']=='column_values' else [])}
    result = []
    for prop in props:
        grouped = {}
        for fact in graph['data_facts']:
            if fact['predicate'] == prop:grouped.setdefault(fact['subject'], []).append(fact)
        for target, facts in grouped.items():
            if len({str(f['value']) for f in facts}) < 2:continue
            incoming = {}
            for edge in graph['object_facts']:
                if edge['object'] == target:incoming.setdefault(edge['predicate'], []).append(edge)
            for relation, edges in incoming.items():
                if len({e['subject'] for e in edges}) < 2:continue
                source_ids={e['source_id'] for f in facts for e in f.get('evidence',[])}
                contributors={edge['subject'] for edge in edges
                    if source_ids.intersection(e['source_id'] for e in edge.get('evidence',[]))}
                result.append({'code':'RELATION_QUALIFIER_COLLISION','entity_id':target,'property_id':prop,
                    'relation_id':relation,'fact_ids':[f['id'] for f in facts],
                    'edge_ids':[e['id'] for e in edges],
                    'blocks_answer_path':prop in projected and len(contributors)>1,
                    'source_supported_participants':sorted(contributors),
                    'reason':'Several participants share this object and several time values. The graph does not bind each participant to its own time value. Represent the qualified relation as an event/association with participant and time identity; do not pick or flatten values.'})
    return result
