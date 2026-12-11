"""Training review boundary: S/G/F/trajectory/scores/reference, with pointer-only reference index."""


def packet(schema, graph, functions, record, question, semantic_audit, value_audit, material, contracts, targets, reference=None):
    from .graph_bindings_v4 import binding_issues
    candidates = record.get('function_candidates', functions)
    from .sequential_schema_v4 import digest
    live = {f['id']: digest(f) for f in functions}
    candidates = [f for f in candidates if live.get(f['id']) != digest(f)]
    trajectory = {'question': question, 'agent_trace': record['trace'], 'function_tests': record['tests'],
        'function_candidates': candidates, 'catalog_validation': record.get('catalog_validation', {}),
        'function_semantic_audit': semantic_audit, 'graph_value_observations': value_audit,
        'binding_issues': binding_issues(schema, graph)}
    refs = {'training_reference':'/training_reference','evaluation': '/evaluation', 'question': '/trajectory/question',
        'agent_trace': '/trajectory/agent_trace', 'function_tests': '/trajectory/function_tests',
        'catalog_validation': '/trajectory/catalog_validation', 'binding_issues': '/trajectory/binding_issues',
        'graph_issues': '/graph/issues', 'constraint_issues': '/graph/constraint_issues',
        'function_semantic_audit': '/trajectory/function_semantic_audit',
        'graph_value_observations': '/trajectory/graph_value_observations'}
    if record.get('candidate_evidence'):
        trajectory['candidate_evidence'] = record['candidate_evidence']
        refs['candidate_evidence'] = '/trajectory/candidate_evidence'
        for index, _ in enumerate(record['candidate_evidence'].get('candidates', [])):
            refs['candidate:'+str(index)] = '/trajectory/candidate_evidence/candidates/'+str(index)
    if 'construction_quality' in graph:refs['build_quality']='/graph/construction_quality'
    if 'issues' not in graph:refs.pop('graph_issues')
    if 'constraint_issues' not in graph:refs.pop('constraint_issues')
    for kind in ('entities','object_facts','data_facts'):
        for index, value in enumerate(graph[kind]):refs['graph:'+kind+':'+value['id']] = '/graph/'+kind+'/'+str(index)
    for kind, values in schema.items():
        for index, value in enumerate(values):refs['schema:'+value['id']] = '/schema/'+kind+'/'+str(index)
    for prefix, values in (('/functions', functions), ('/trajectory/function_candidates', candidates)):
        for index, value in enumerate(values):
            refs['function:'+value['id']] = prefix+'/'+str(index)
            for j,step in enumerate(value['steps']):refs['function:'+value['id']+':step:'+step['id']]=prefix+'/'+str(index)+'/steps/'+str(j)
    for index, test in enumerate(record['tests']):
        prefix = '/trajectory/function_tests/'+str(index)
        refs['test:'+str(index)] = prefix
        trace = test.get('result', {}).get('trace', test.get('function_trace', []))
        suffix = '/result/trace/' if 'result' in test else '/function_trace/'
        for step_index, step in enumerate(trace):refs['test:'+str(index)+':step:'+step['step_id']] = prefix+suffix+str(step_index)
    for index, event in enumerate(record['trace']['events']):refs['agent:'+str(event['turn'])] = '/trajectory/agent_trace/events/'+str(index)
    for index, _ in enumerate(trajectory['binding_issues']):refs['binding:'+str(index)] = '/trajectory/binding_issues/'+str(index)
    for index, row in enumerate(semantic_audit):refs['semantic_audit:'+row['function_id']] = '/trajectory/function_semantic_audit/'+str(index)
    # Source snippets are already attached to S/G/F. Do not send the raw corpus or gold.
    cited = set()
    def visit(value):
        if isinstance(value, dict):
            if 'source_id' in value and value['source_id'] in material:cited.add(value['source_id'])
            for child in value.values():visit(child)
        elif isinstance(value, list):
            for child in value:visit(child)
    for value in (schema, graph, functions, candidates):visit(value)
    return {'schema': schema, 'graph': graph, 'functions': functions, 'trajectory': trajectory,
        'evaluation': record['metrics'], 'training_reference': reference, 'review_contract': {'execution_refs': refs,
        'original_source_ids': sorted(cited), 'repair_targets': targets, 'operator_contracts': contracts,
        'evidence_policy': 'evidence.source_id must name an original source listed here, with a verbatim quote already evidenced in S/G/F. execution_refs must select an exact reference key, a listed shortcut, or a concrete JSON Pointer that exists under schema, graph, functions, trajectory, evaluation or training_reference. Invalid and metadata-only paths are rejected; review_contract is metadata, not evidence. No raw corpus is supplied. training_reference is a diagnostic label, not source evidence.',
        'reference_policy': 'Training reference is for diagnosing answer discrepancies only, not source evidence or a patch instruction. Flag unsupported labels and corpus gaps. Never copy reference values into Schema, graph or function constants.',
        'scoring_policy': 'HybridQA F1 compares normalized token counts without word-order dependence. If F1 < 1, changing list order alone cannot fix the mismatch; do not diagnose a pure sorting fault from EM=0.'}}
