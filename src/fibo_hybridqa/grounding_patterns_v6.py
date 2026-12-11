"""Heuristic grounding-pattern observations; never a catalog admission gate."""
from collections import Counter

SUBSTANTIVE_OPERATORS={
    'lookup_entities','lookup_fact','lookup_schema','traverse_relations',
    'filter_categorical','filter_numeric','filter_set_overlap',
    'filter_relation_connected','aggregate_values','calculate'}

ADAPTER_OPERATORS={
    'select_ids','project_properties','column_values','select_value',
    'format_values','text_span'}


def compose_grounding_context(schema,coverage=None):
    """Compact structural hints for Compose; never includes question values or gold."""
    from .graph_quality_v6 import concept_path_probes
    paths=[]
    for probe in concept_path_probes(schema,coverage):
        paths.append({'association_class':probe['association_class'],
            'participant_edges':probe['edges'],
            'preferred_intermediate_kind':'entity_records'})
    return {
        'preferred_order':['reuse_existing','specialization','adaptation','pipeline'],
        'helper_whitelist':sorted(ADAPTER_OPERATORS),
        'association_paths':paths,
        'query_literals_used':False,
        'uses_gold':False,
        'instruction':('When an association path has a stable intermediate class, prefer a records-producing '
                       'helper and a downstream specialization/adaptation over one monolithic lookup-heavy pipeline.'),
    }


def classify_grounding(function):
    substantive=[
        step['operator'] for step in function['steps']
        if step['operator'] in SUBSTANTIVE_OPERATORS]
    adapters=[
        step['operator'] for step in function['steps']
        if step['operator'] in ADAPTER_OPERATORS]
    unknown=[
        step['operator'] for step in function['steps']
        if step['operator'] not in SUBSTANTIVE_OPERATORS|ADAPTER_OPERATORS]
    if unknown:
        pattern='ambiguous'
    elif not substantive:
        pattern='invalid_shape'
    elif len(substantive)==1:
        pattern='adaptation' if adapters else 'specialization'
    else:
        pattern='pipeline'
    suggestion=None
    collection_specializable={
        'filter_categorical','filter_numeric','filter_set_overlap','aggregate_values'}
    if (
        pattern=='pipeline'
        and len(substantive)==2
        and substantive[0]=='lookup_entities'
        and substantive[1] in collection_specializable
        and not any(operator in ('traverse_relations','lookup_entities','lookup_fact','lookup_schema')
                    for operator in substantive[1:])
    ):
        suggestion='PIPELINE_COULD_SPECIALIZE_WITH_ENTITY_RECORDS'
    elif (
        pattern=='pipeline'
        and len(substantive)>=3
        and substantive[0]=='lookup_entities'
        and not any(operator in ('aggregate_values','calculate') for operator in substantive)
    ):
        suggestion='PIPELINE_HAS_ENTITY_RECORDS_BOUNDARY'
    return {
        'pattern':pattern,
        'substantive_operators':substantive,
        'adapter_operators':adapters,
        'substantive_count':len(substantive),
        'adapter_count':len(adapters),
        'suggestion':suggestion,
        'heuristic':True,
        'affects_catalog_admission':False,
        'operator_policy':{
            'helper_whitelist':sorted(ADAPTER_OPERATORS),
            'other_operators_are_substantive':True,
        },
    }


def summarize_grounding(function_audit):
    observations={
        row['function_id']:row.get('grounding_observation',{})
        for row in function_audit
    }
    patterns=Counter(
        value.get('pattern','unknown') for value in observations.values()
    )
    suggestions=Counter(
        value['suggestion'] for value in observations.values()
        if value.get('suggestion')
    )
    return {
        'pattern_counts':dict(sorted(patterns.items())),
        'suggestion_counts':dict(sorted(suggestions.items())),
        'functions':observations,
        'heuristic':True,
        'semantics_verified':False,
        'affects_catalog_admission':False,
    }
