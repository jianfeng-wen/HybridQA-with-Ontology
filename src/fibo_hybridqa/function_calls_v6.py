"""Use existing grounded slot extraction and unit-aware v6 execution."""
from .frozen_function_agent import extract_arguments
from .oak_runtime_v6 import run_function

def call_from_question(client,question,function,schema,graph,cache):
    args,slots=extract_arguments(client,question,function,schema,graph,cache)
    return run_function(function,args,schema,graph),{'arguments':args,**slots}
