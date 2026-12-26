"""Concept-level graph reachability gates that never use question literals or gold."""
from collections import Counter

from . import sequential_schema_v4 as s


def _covered_ids(coverage):
    checks=coverage.get('checks',[]) if isinstance(coverage,dict) else (coverage or [])
    return {schema_id for check in checks if check.get('status')=='covered'
            for schema_id in check.get('schema_ids',[])}


def concept_path_probes(schema,coverage=None):
    """Describe only association-class participant edges required by covered concepts."""
    covered=_covered_ids(coverage)
    # An error/empty coverage object is not evidence that every Schema association
    # is required. Only an omitted coverage argument enables the conservative
    # "all association classes" fallback.
    if coverage is not None and not covered:return []
    classes={c['id']:c for c in schema.get('classes',[])}
    probes=[]
    for class_id,association in classes.items():
        # Foundation interval boundaries are optional when the source omits one;
        # they are not business participants required by every instance.
        if class_id.startswith('TimeCore_'):
            continue
        participants=[p for p in schema.get('object_properties',[]) if p.get('domain')==class_id
                      and (not covered or p['id'] in covered)]
        if len(participants)!=2:continue
        object_ids={p['id'] for p in schema.get('object_properties',[]) if p.get('domain')==class_id}
        primary_key=association.get('primary_key',[])
        # A normal composite entity such as Club/Stadium/Team has a data-valued
        # primary key. Reified relations use participant object properties in
        # their key, even when they also carry qualifier data properties.
        if primary_key and not any(path and path[-1] in object_ids for path in primary_key):
            continue
        edges=[{'property_id':p['id'],'target_class':p['range']} for p in participants]
        probes.append({'association_class':class_id,
            'association_label':association.get('label',class_id),
            'edges':edges,'query_literals_used':False})
    return probes


def assess_graph_quality(schema,graph,coverage=None):
    """Check binding integrity and at least one fully populated covered path."""
    entities={e['id']:e for e in graph.get('entities',[])}
    probes=[]
    issues=[]
    identity_checks = []
    identity_props = [p for p in schema.get('data_properties', [])
                      if p.get('semantic_role') in ('identity_name', 'identity_identifier', 'identity_alias', 'identity_descriptor')]
    from .graph_bindings_v4 import identity_rule
    for entity in entities.values():
        descriptors = [p['id'] for p in identity_props if s.subclass(entity['class_id'], p['domain'], schema)]
        if not descriptors:
            continue  # Historical schemas are not silently migrated.
        found = [f for f in graph.get('data_facts', []) if f['subject'] == entity['id']
                 and f['predicate'] in descriptors and str(f['value']).strip() and f.get('evidence')]
        _, keys = identity_rule(schema, entity['class_id'])
        identity_checks.append({'entity_id': entity['id'], 'descriptor_fact_count': len(found),
                                'declared_key': bool(keys)})
        if not found:
            issues.append({'code': 'identity_attribute_missing', 'severity': 'critical',
                'entity_id': entity['id'], 'property_ids': descriptors,
                'message': 'Declared identity attributes must be extracted as facts; a label is insufficient.'})
        elif not keys:
            issues.append({'code': 'identity_merge_key_unresolved', 'severity': 'warning',
                'entity_id': entity['id'],
                'message': 'Identity descriptors exist but no declared cross-source key; preserve source-local identity.'})
    if isinstance(coverage,dict) and (coverage.get('error') or coverage.get('all_required_covered') is False):
        issues.append({'code':'requirements_coverage_unverified','severity':'warning',
            'message':'Requirement-to-Schema coverage is unavailable; association path probes were not inferred from the full Schema.'})
    for probe in concept_path_probes(schema,coverage):
        association_ids=[eid for eid,entity in entities.items()
                         if s.subclass(entity['class_id'],probe['association_class'],schema)]
        passed_ids=[]
        edge_counts={edge['property_id']:0 for edge in probe['edges']}
        for fact in graph.get('object_facts',[]):
            if fact['predicate'] in edge_counts and fact['subject'] in association_ids:
                edge_counts[fact['predicate']]+=1
        for entity_id in association_ids:
            complete=True
            for edge in probe['edges']:
                matches=[fact for fact in graph.get('object_facts',[])
                         if fact['subject']==entity_id
                         and fact['predicate']==edge['property_id']
                         and fact['object'] in entities
                         and s.subclass(entities[fact['object']]['class_id'],
                                        edge['target_class'],schema)]
                if not matches:complete=False
            if complete:passed_ids.append(entity_id)
        row={**probe,'status':'passed' if passed_ids else 'failed',
             'association_instance_count':len(association_ids),
             'edge_fact_counts':edge_counts,
             'complete_instance_ids':passed_ids[:20],
             'complete_instance_count':len(passed_ids)}
        probes.append(row)
        if not passed_ids:
            issues.append({'code':'required_concept_path_empty','severity':'critical',
                'association_class':probe['association_class'],
                'property_ids':[edge['property_id'] for edge in probe['edges']],
                'message':'No association instance has every covered participant edge.'})
    binding=graph.get('binding_report') or {}
    omissions=graph.get('schema_boundary_omissions') or []
    if omissions:
        issues.append({'code':'schema_boundary_omissions','severity':'warning',
            'count':len(omissions),
            'message':'Source facts with unresolved domain/range semantics were omitted from the graph and must be treated as Schema expressivity limits.'})
    covered_objects={p['id']:p for p in schema.get('object_properties',[])
                     if p['id'] in _covered_ids(coverage)}
    probe_by_property={edge['property_id']:probe for probe in probes
                       for edge in probe['edges']}
    binding_critical=0;downgraded=[]
    for issue in binding.get('issues',[]):
        if issue.get('severity')!='critical':continue
        predicate=issue.get('predicate')
        probe=probe_by_property.get(predicate)
        if predicate in covered_objects and probe and probe['status']=='passed':
            downgraded.append({'code':'partial_participant_missing','severity':'warning',
                'item_id':issue.get('item_id'),'predicate':predicate,
                'requested':issue.get('requested'),
                'message':'Participant reference is unresolved, but the covered association path has at least one complete instance.'})
        else:binding_critical+=1
    issues.extend(downgraded)
    if binding_critical:
        issues.append({'code':'critical_binding_failures','severity':'critical',
            'count':binding_critical,
            'message':'Critical typed-reference binding failures remain in the graph.'})
    from .temporal_foundation_v6 import audit as temporal_audit
    temporal = temporal_audit(schema, graph)
    issues.extend({**row, 'severity': 'critical'} for row in temporal['errors'])
    severity=Counter(row['severity'] for row in issues)
    from .graph_execution_policy_v6 import POLICY, partition
    blocking, advisory = partition(issues)
    return {'version':'concept-path-quality-v1',
            'execution_policy': POLICY, 'execution_passed': not blocking,
            'blocking_issues': blocking, 'advisory_issues': advisory,
            'temporal_connectivity':temporal,
            'identity_readiness': {'checks': identity_checks, 'semantics_verified': False},
        'uses_question_literals':False,'uses_gold':False,
        'probe_count':len(probes),'passed_probe_count':sum(r['status']=='passed' for r in probes),
        'probes':probes,'issues':issues,
        'critical_count':severity.get('critical',0),'warning_count':severity.get('warning',0),
        'binding_passed':not binding_critical,
        'downgraded_binding_issue_count':len(downgraded),
        'passed':severity.get('critical',0)==0}


def graph_quality_passed(graph):
    from .graph_execution_policy_v6 import execution_passed
    return execution_passed(graph.get('graph_quality') or {})


def freeze_readiness(functions,results,runtime_incidents):
    blockers=[]
    if not functions:blockers.append('no_validated_functions')
    if runtime_incidents:blockers.append('runtime_incidents')
    if not all(row.get('graph_execution_passed', row.get('graph_quality_passed',False)) for row in results):
        blockers.append('graph_quality_failed')
    if not all(row.get('ontology_review_passed',False) for row in results):
        blockers.append('ontology_review_failed')
    return {'ready':not blockers,'blockers':blockers}
