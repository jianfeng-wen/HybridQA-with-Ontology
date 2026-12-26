"""OaK execution-only function catalog validation. No reference answers or scores."""
from copy import deepcopy

from . import sequential_schema_v4 as s
from .domain_kernel_v6 import useful
from .function_calls_v6 import call_from_question
from .function_semantic_audit_v6 import empty_result_diagnostic
from .oak_runtime_v6 import run_function
from .operator_contracts import ContractError
from .program_contract_v6 import validate_program
from .requirements_v2 import validate_portability


def check_proposal(previous,proposal,schema,material,graph=None):
    from .function_specialization_v6 import validate as validate_specialization
    for fn in proposal.get('upsert',[]):validate_specialization(fn,schema,material,graph)
    # Give the model a precise collection/ID error before symbolic dummy inputs
    # reach the lower-level operator argument validator.
    for fn in proposal.get('upsert',[]):validate_program(s.FunctionDef.model_validate(fn).model_dump(),schema)
    library,tests=s.patch_functions(previous,proposal,schema,material)
    ids={f['id'] for f in library}
    if any(t['function_id'] not in ids for t in tests):raise ValueError('Test references unknown function')
    tested={t['function_id'] for t in tests}
    missing={f['id'] for f in proposal['upsert']}-tested
    if missing:raise ValueError('Every added/modified function needs a Gt execution test: '+repr(sorted(missing)))
    # Helper inputs may come from other tool outputs, so query slots are optional.
    if graph is not None:validate_portability(proposal,graph)
    return proposal


def exercise(client,question,schema,graph,library,tests,cache):
    index={f['id']:f for f in library};records=[]
    for test in tests:
        record=deepcopy(test)
        binding=None
        try:
            fn=index[test['function_id']]
            record['definition_sha256']=s.digest(fn)
            record['binding_mode']='query' if test['arguments'] is None else 'explicit_fixture'
            record['query_call_verified']=False
            if test['arguments'] is None:
                result,binding=call_from_question(client,question,fn,schema,graph,cache)
                record['parameter_extraction']=binding
                record['query_call_verified']=True
            else:result=run_function(fn,test['arguments'],schema,graph)
            expected=test.get('expectation','executes')
            def has_value(value):
                if isinstance(value,(list,dict)):
                    return any(has_value(v) for v in (value.values() if isinstance(value,dict) else value))
                return value is not None and not (isinstance(value,str) and not value.strip())
            empty=not has_value(result['value'])
            record['result']=result
            if expected=='empty' and not empty:raise ContractError('TEST_EXPECTATION','Expected an empty result')
            if expected=='nonempty' and empty:raise ContractError('EMPTY_RESULT','Test requires a nonempty result; inspect bindings/coverage')
            record.update(status='passed',result=result,acceptance_basis='execution_only')
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError,SyntaxError) as exc:
            record.update(status='failed',error=str(exc)[:2000],
                          function_trace=getattr(exc,'partial_trace',[]),acceptance_basis='execution_only')
            binding=getattr(exc,'parameter_extraction',binding)
            if binding is not None:record['parameter_extraction']=binding
            record['error_code']=getattr(exc,'code','EXECUTION_FAILURE')
        trace=record.get('result',{}).get('trace',record.get('function_trace',[]))
        record['empty_result_diagnostic']=empty_result_diagnostic(index[test['function_id']], trace,
            (binding or {}).get('arguments',test.get('arguments') or {})) if test['function_id'] in index else None
        # answers_question is legacy descriptive metadata, never an admission gate.
        records.append(record)
    return records


def accepted_execution_tests(functions,tests):
    """Only record probes for the exact executed version retained in F."""
    index={f['id']:f for f in functions}
    for test in tests:
        fn=index.get(test['function_id'])
        if test.get('status')!='passed' or fn is None:continue
        if test.get('definition_sha256')!=s.digest(fn):continue
        yield fn,test


def compatible_catalog(library,schema,material):
    from .function_specialization_v6 import validate as validate_specialization
    valid=[];rejected=[]
    for fn in library:
        try:
            validate_specialization(fn,schema,material)
            validate_program(fn,schema)
            s.patch_functions([],{'upsert':[fn],'remove_ids':[],'tests':[],'rationale':'Check retained tool contract'},schema,material)
            valid.append(fn)
        except (ValueError,KeyError,TypeError) as exc:rejected.append({'function_id':fn['id'],'reason':str(exc)[:1200]})
    return valid,rejected


def select_catalog(previous,proposal,library,records,schema=None,material=None):
    """Keep prior validated tools; never replace one with a failing candidate."""
    previous={f['id']:f for f in previous if f['id'] not in proposal['remove_ids']}
    proposed={f['id']:f for f in library};upserts={f['id'] for f in proposal['upsert']}
    pending=[];accepted=[]
    for fid in upserts:
        tests=[r for r in records if r['function_id']==fid]
        # Negative cases are useful checks, but cannot establish that a tool
        # can produce a source-backed result on any input.
        positive = any(t.get('definition_sha256') == s.digest(proposed[fid])
                       and t.get('result', {}).get('fact_ids')
                       and useful(t['result']['value']) for t in tests)
        if positive and all(t['status']=='passed' for t in tests):
            previous[fid]=proposed[fid];accepted.append(fid)
        else:pending.append(fid)
    # Library order is deterministic across checkpoints.
    catalog=sorted(previous.values(),key=lambda f:f['id'])
    rejected=[]
    if schema is not None:catalog,rejected=compatible_catalog(catalog,schema,material)
    return catalog,{'acceptance_basis':'supported_execution_v1','validated_function_ids':[f['id'] for f in catalog],
                    'accepted_upsert_ids':sorted(accepted),'pending_upsert_ids':sorted(pending),
                    'removed_ids':proposal['remove_ids'],'uses_gold':False,'uses_em_f1':False,
                    'requires_answer_ready':False,'incompatible_retained_functions':rejected}
