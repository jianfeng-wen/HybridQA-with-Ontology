"""Apply declared equivalent-property entailments and report extraction gaps."""
from copy import deepcopy
from . import sequential_schema_v4 as s
from .source_units_hybridqa_v5 import build_graph as source_build
from .schema_policy_v4 import equivalent_groups, graph_constraint_issues


def enrich(schema,value):
    graph=deepcopy(value);groups=equivalent_groups(schema);derivations=[]
    for kind in ('object_facts','data_facts'):
        key='object' if kind=='object_facts' else 'value'
        seen={(f['subject'],f['predicate'],f[key]) for f in graph[kind]}
        for fact in list(graph[kind]):
            aliases=next(g for g in groups if fact['predicate'] in g)
            for alias in sorted(aliases-{fact['predicate']}):
                identity=(fact['subject'],alias,fact[key])
                if identity in seen:continue
                inferred={**deepcopy(fact),'id':'Equivalent_'+s.digest([kind,fact['id'],alias])[:24],'predicate':alias}
                graph[kind].append(inferred);seen.add(identity)
                derivations.append({'fact_id':inferred['id'],'source_fact_id':fact['id'],
                                    'rule':'owl:equivalentProperty','predicate':alias})
    graph['equivalence_derivations']=derivations
    graph['constraint_issues']=graph_constraint_issues(schema,graph)
    return graph


def build_graph(client,prompt,source,schema,cache,repair_feedback=None):
    graph,key,units=source_build(client,prompt,source,schema,cache,repair_feedback=repair_feedback)
    return enrich(schema,graph),key,units
