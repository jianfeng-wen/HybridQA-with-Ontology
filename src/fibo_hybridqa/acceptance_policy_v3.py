"""Extended instance completeness is a separate executable adoption condition."""
from .judge_v4 import acceptance_gate as base_gate


def acceptance_gate(before_schema,candidate_schema,before_graph,candidate_graph,
                    before_score,candidate_score,task_tests,regression,logical_ok):
    gate=base_gate(before_schema,candidate_schema,before_graph,candidate_graph,
                   before_score,candidate_score,task_tests,regression,logical_ok)
    gate['constraint_issues']=candidate_graph.get('constraint_issues',[])
    if gate['constraint_issues']:
        gate['function_status']='pending'
        if gate['schema_status']=='adopted':gate['schema_status']='pending'
        gate['reason']='Candidate graph has unresolved schema completeness/constraint diagnostics; do not freeze its functions'
    return gate
