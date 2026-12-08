"""Categorized model diagnosis plus independent, deterministic acceptance gates."""
from copy import deepcopy
from decimal import Decimal
from typing import Literal
from pydantic import Field
from . import sequential_schema_v4 as s
from .graph_bindings_v4 import binding_issues


class AcceptanceCheck(s.Strict):
    kind:Literal['schema_logic','graph_binding','function_execution','task_answer','regression','runtime_fix','source_evidence']
    description:str


class Issue(s.Strict):
    id:str
    category:Literal['schema','graph','function_coverage','function','slots','executor','answer_output']
    target_id:str|None=None
    observation:str
    execution_refs:list[str]=Field(default_factory=list)
    evidence:list[s.Evidence]=Field(default_factory=list)
    root_cause_hypothesis:str
    repair_action:str
    acceptance:list[AcceptanceCheck]=Field(min_length=1)
    blocking:bool=True


class Diagnosis(s.Strict):
    summary:str
    issues:list[Issue]


class Repair(s.Strict):
    schema_patch:s.Patch
    function_patch:s.FunctionPatch
    graph_feedback:list[str]=Field(default_factory=list)


def validate_diagnosis(value,material,execution_index=None):
    for issue in value['issues']:
        s.check_evidence(issue['evidence'],material)
        if not issue['execution_refs'] and not issue['evidence']:
            raise ValueError('Diagnosis needs a concrete source or execution reference: '+issue['id'])
        if execution_index is not None and not set(issue['execution_refs'])<=execution_index.keys():
            raise ValueError('Unknown execution reference; use keys from execution_index')
    return value


def execution_index(record,schema):
    result={'evaluation':record['metrics']}
    for i,t in enumerate(record['tests']):
        result['test:'+str(i)]=t
        for step in t.get('result',{}).get('trace',t.get('function_trace',[])):
            result['test:'+str(i)+':step:'+step['step_id']]=step
    for e in record['trace']['events']:result['agent:'+str(e['turn'])]=e
    for i,b in enumerate(binding_issues(schema,record['graph'])):result['binding:'+str(i)]=b
    return result


def routes(diagnosis):
    mapping={'schema':'joint_repair','graph':'rebuild_graph','function_coverage':'compose_function',
             'function':'repair_function','slots':'repair_slots','executor':'runtime_incident','answer_output':'repair_function_output'}
    return [{'issue_id':x['id'],'category':x['category'],'route':mapping[x['category']],
             'blocks_freeze':x['blocking']} for x in diagnosis['issues']]


def runtime_blockers(diagnoses):
    return [x for d in diagnoses for x in d['issues'] if x['category']=='executor' and x['blocking']]


def structural_quality(schema,graph):
    return {'binding_errors':len(binding_issues(schema,graph)),
            'quarantined':len(graph.get('quarantined',[])),
            'valid_source_facts':len(graph['object_facts'])+len(graph['data_facts'])}


def acceptance_gate(before_schema,candidate_schema,before_graph,candidate_graph,
                    before_score,candidate_score,task_tests,regression,logical_ok):
    """Do not use a tiny answer-span F1 change to veto schema structure wholesale."""
    old=structural_quality(before_schema,before_graph);new=structural_quality(candidate_schema,candidate_graph)
    task_passed=any(t.get('answers_question') and t.get('arguments') is None and t.get('semantic_status')=='passed' for t in task_tests)
    regression_ok=not regression
    structural_improved=(new['binding_errors']<old['binding_errors'] or new['quarantined']<old['quarantined'])
    qa_improved=candidate_score['em']>before_score['em']
    schema_changed=s.digest(before_schema)!=s.digest(candidate_schema)
    schema_status='unchanged' if not schema_changed else (
        'adopted' if logical_ok and regression_ok and (structural_improved or qa_improved or task_passed) else
        'pending' if logical_ok else 'rejected')
    function_status='adopted' if logical_ok and regression_ok and task_passed else 'pending'
    return {'schema_status':schema_status,'function_status':function_status,
            'logical_ok':logical_ok,'task_function_answer_passed':task_passed,
            'regression_failures':regression,'before_structure':old,'candidate_structure':new,
            'before_score':before_score,'candidate_score':candidate_score,
            'reason':'Separate structural validity/binding evidence from QA surface F1; pending candidates retained.'}
