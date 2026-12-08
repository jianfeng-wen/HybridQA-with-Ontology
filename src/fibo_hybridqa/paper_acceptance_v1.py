"""Accept verified definitions by execution, leaving answer quality to Eval/Judge."""


def acceptance_gate(before_schema,candidate_schema,before_graph,candidate_graph,
                    before_score,candidate_score,task_tests,regression,logical_ok):
    return {'schema_status':'adopted' if logical_ok else 'rejected',
            'function_status':'adopted' if logical_ok else 'pending',
            'logical_ok':logical_ok,'acceptance_basis':'execution_only',
            'uses_em_f1':False,'constraint_issues':candidate_graph.get('constraint_issues',[]),
            'execution_regression_diagnostics':regression,
            'reason':'Candidate catalog contains only previously validated tools or execution-validated upserts. QA scores and graph-completeness diagnostics go to Eval/Judge, not function admission.'}
