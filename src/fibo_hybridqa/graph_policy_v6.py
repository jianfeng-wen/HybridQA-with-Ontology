"""Source-grounded closure of named OWL axioms, with derivation provenance."""
from copy import deepcopy
from . import sequential_schema_v4 as s
from .source_units_hybridqa_v6 import build_graph as source_build
from .schema_policy_v6 import graph_constraint_issues


def enrich(schema,value):
    graph=deepcopy(value)
    props={p['id']:p for kind in ('object_properties','data_properties') for p in schema[kind]}
    inverses={p['id']:set(p.get('inverse_properties',[])) for p in schema['object_properties']}
    for p in schema['object_properties']:
        for target in p.get('inverse_properties',[]):inverses.setdefault(target,set()).add(p['id'])
    derivations=list(graph.get('axiom_derivations',[]))
    equivalent_derivations=list(graph.get('equivalence_derivations',[]))
    for kind in ('object_facts','data_facts'):
        key='object' if kind=='object_facts' else 'value'
        def identity_for(f,subject,predicate,target):
            unit=f.get('unit') or {}
            return (subject,predicate,target,*([unit.get(k) for k in ('kind','unit','multiplier')] if kind=='data_facts' else []))
        seen={identity_for(f,f['subject'],f['predicate'],f[key]) for f in graph[kind]}
        # A queue gives closure across equivalent -> subproperty -> inverse
        # combinations. Triple/value deduplication also terminates cyclic axioms.
        pending=list(graph[kind]);index=0
        while index<len(pending):
            fact=pending[index];index+=1;pid=fact['predicate']
            aliases=set(props[pid].get('equivalent_properties',[])) | {
                p['id'] for p in props.values() if pid in p.get('equivalent_properties',[])}
            consequences=[(a,False,'owl:equivalentProperty') for a in sorted(aliases-{pid})]
            consequences += [(a,False,'rdfs:subPropertyOf') for a in props[pid].get('superproperties',[])]
            if kind=='object_facts':consequences += [(a,True,'owl:inverseOf') for a in sorted(inverses.get(pid,set()))]
            for alias,reverse,rule in consequences:
                subject=fact[key] if reverse else fact['subject']
                target=fact['subject'] if reverse else fact[key]
                identity=identity_for(fact,subject,alias,target)
                if identity in seen:continue
                # Retain literal units and source quotes, never change the value.
                inferred={**deepcopy(fact),'id':'Axiom_'+s.digest([kind,*identity])[:24],
                          'subject':subject,'predicate':alias,key:target}
                graph[kind].append(inferred);pending.append(inferred);seen.add(identity)
                row={'fact_id':inferred['id'],'source_fact_id':fact['id'],
                     'rule':rule,'schema_ids':[pid,alias],'predicate':alias}
                derivations.append(row)
                if rule=='owl:equivalentProperty':equivalent_derivations.append(row)
    graph['axiom_derivations']=derivations
    graph['equivalence_derivations']=equivalent_derivations
    # Keep canonical extracted class_id and entity IDs. These are entailed type
    # assertions, not duplicate entities or owl:sameAs identity merges.
    graph['class_assertions']=[{'entity_id':e['id'],'class_id':c['id'],
        'source_class_id':e['class_id'],'rule':'rdfs:subClassOf/owl:equivalentClass'}
        for e in graph['entities'] for c in schema['classes']
        if c['id']!=e['class_id'] and s.subclass(e['class_id'],c['id'],schema)]
    graph['constraint_issues']=graph_constraint_issues(schema,graph)
    return graph


def build_graph(client,prompt,source,schema,cache,repair_feedback=None,previous_graph=None):
    graph,key,units=source_build(client,prompt,source,schema,cache,repair_feedback=repair_feedback,previous_graph=previous_graph)
    graph=enrich(schema,graph)
    from .relation_scope_v6 import qualifier_collisions
    graph['relation_scope_issues']=qualifier_collisions(schema,graph)
    return graph,key,units
