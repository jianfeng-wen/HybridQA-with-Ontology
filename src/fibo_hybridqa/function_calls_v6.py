"""Use existing grounded slot extraction and unit-aware v6 execution."""
from .frozen_function_agent import extract_arguments as base_extract_arguments
from .oak_runtime_v6 import run_function, dispatch
from .slot_candidates_v6 import constrain_slots
from .operator_contracts import ContractError
from .grounding_v6 import ground_numeric_arguments
from .schema_arguments_v6 import extract as extract_schema_arguments
from copy import deepcopy


def extract_arguments(client,question,function,schema,graph,cache):
    schema_args, schema_bindings = extract_schema_arguments(client,question,function,schema,cache)
    literals = deepcopy(function)
    literals['parameters'] = [p for p in function['parameters'] if p['kind'] != 'schema_element']
    constrained, candidates = constrain_slots(literals,schema,graph)
    conflicts = [v['parameter'] for v in candidates if v['status'] == 'declared_enum_conflicts_with_observed_values']
    if conflicts:
        raise ContractError('SLOT_CANDIDATE_CONFLICT', 'Declared enum has no observed field values for '+', '.join(conflicts))
    args, binding = base_extract_arguments(client,question,constrained,schema,graph,cache,dispatcher=dispatch)
    args.update(schema_args)
    args, normalizations = ground_numeric_arguments(function,args,binding,question,schema)
    return args, {**binding, 'categorical_candidates': candidates, 'normalizations': normalizations,
                  'schema_bindings': schema_bindings}

def call_from_question(client,question,function,schema,graph,cache):
    args,slots=extract_arguments(client,question,function,schema,graph,cache)
    binding = {'arguments':args,**slots}
    try:
        return run_function(function,args,schema,graph),binding
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
        exc.parameter_extraction = binding
        raise
