"""Synthesize and execute a constrained reusable same-period share function."""
from copy import deepcopy
import json
from pathlib import Path
from typing import Literal

from pydantic import Field

from .qa_operators import Selector, execute
from .schema_workflow import digest, parse
from .scoped_review import Strict


class FunctionSpec(Strict):
    name: Literal["category_share_same_period"]
    description: str = Field(min_length=1)
    inputs: Literal["member_selectors_and_whole_selector"]
    output: Literal["ratio_with_source_evidence"]
    steps: list[Literal["lookup_members","lookup_whole","check_same_period","share"]]


class Arguments(Strict):
    members: list[Selector] = Field(min_length=1)
    whole: Selector


BASE_STEPS = ["lookup_members","lookup_whole","share"]
SAFE_STEPS = ["lookup_members","lookup_whole","check_same_period","share"]
PROMPT = """Compose a reusable structured function for same-period share of a verified total.
Return only the supplied function schema. Use lookup_members to resolve the numerator observations,
lookup_whole to resolve the denominator observation, check_same_period to compare the resolved
period IDs, and share to compute the ratio with verified partition evidence. Bind parameters instead
of naming a company, metric, date or cell. Do not emit code, formulas or additional steps.
One short description is enough."""


def synthesize(client):
    raw, usage, finish = client.complete(PROMPT,{"task":"Reuse across compatible reports with different labels",
        "operators":{"lookup_members":"lookup each member selector","lookup_whole":"lookup total selector",
                     "check_same_period":"guard actual resolved period","share":"verified membership and arithmetic"},
        "output_schema":FunctionSpec.model_json_schema()})
    if finish != "stop":
        raise ValueError("Incomplete synthesis")
    spec = validate_spec(parse(raw))
    return spec.model_dump(), {"finish_reason":finish,"usage":usage}


def validate_spec(value, *, require_safe=True):
    spec = FunctionSpec.model_validate(value)
    allowed = [SAFE_STEPS] if require_safe else [BASE_STEPS,SAFE_STEPS]
    if spec.steps not in allowed:
        raise ValueError("invalid_function_steps")
    return spec


def run_function(graph, definition, arguments, *, pilot_allow_unguarded=False):
    spec = validate_spec(definition,require_safe=not pilot_allow_unguarded)
    args = Arguments.model_validate(arguments)
    parameters = args.model_dump(exclude_none=True)
    trace = {"function":spec.name,"context_id":graph["context_id"],"arguments":parameters,
             "steps":[],"resolved_period_ids":None,"answer":None,"failure":None}
    resolved = []
    for step in spec.steps:
        if step in {"lookup_members","lookup_whole"}:
            group = parameters["members"] if step=="lookup_members" else [parameters["whole"]]
            lookups = [execute(graph,{"operation":"lookup","selectors":[selector]}) for selector in group]
            trace["steps"].append({"step":step,"lookups":lookups})
            failure = next((item["failure"] for item in lookups if item["failure"]),None)
            if failure:
                trace["failure"] = {"step":step,**failure}
                return trace
            resolved.extend([item["operands"][0] for item in lookups])
            if step=="lookup_whole":
                trace["resolved_period_ids"] = [item["bindings"].get("period",[]) for item in resolved]
        elif step=="check_same_period":
            periods = trace["resolved_period_ids"]
            passed = all(len(ids)==1 for ids in periods) and len({ids[0] for ids in periods})==1
            trace["steps"].append({"step":step,"passed":passed})
            if not passed:
                trace["failure"] = {"step":step,"stage":"validation","code":"function_period_mismatch"}
                return trace
        else:
            result = execute(graph,{"operation":"share","selectors":[*parameters["members"], parameters["whole"]]})
            trace["steps"].append({"step":step,"execution":result})
            trace["answer"] = result["answer"]
            if result["failure"]:
                trace["failure"] = {"step":step,**result["failure"]}
    return trace


def propose_function_repair(definition, trace):
    """Propose one declarative change from a trace that returned a mixed-period ratio."""
    spec = validate_spec(definition,require_safe=False)
    periods = trace["resolved_period_ids"] or []
    if (trace["function"] != spec.name or "check_same_period" in spec.steps or not trace["answer"]
        or len(periods)<2 or not all(len(ids)==1 for ids in periods)
        or len({ids[0] for ids in periods}) < 2):
        return {"status":"no_proposal"}
    revised = deepcopy(spec.model_dump())
    revised["steps"].insert(revised["steps"].index("share"),"check_same_period")
    validate_spec(revised)
    return {"status":"proposed","code":"missing_same_period_guard","before_steps":spec.steps,
            "after_steps":revised["steps"],"insert_before":"share","observed_period_ids":periods,"definition":revised}


def load_validated_function(registry_path, name):
    path = Path(registry_path)
    registry = json.loads(path.read_text(encoding="utf-8"))
    if registry.get("status") != "validated_trial" or name not in registry["functions"]:
        raise ValueError("Function not in the validated trial registry")
    record = registry["functions"][name]
    definition = validate_spec(record["definition"]).model_dump()
    if definition["name"] != name or digest(definition) != record["definition_sha256"]:
        raise ValueError("Function definition does not match registry")
    for key in ("validation_report","repair_report"):
        report = json.loads((path.parent/record[key]).read_text(encoding="utf-8"))
        if digest(report) != record[f"{key}_sha256"]:
            raise ValueError("Function validation report does not match registry")
    return definition


def answer_with_function(graph, question, client, definition):
    from .query_planner import PROMPT, answer_question

    def call(observations, query):
        selectors = [s.model_dump(exclude_none=True) for s in query.selectors]
        if (query.operation != "share" or len(selectors) < 2
            or query.presentation != "signed" or query.value_mode != "normalized"):
            return {"answer":None,"failure":{"stage":"function_selection","code":"share_plan_required"}}
        return run_function(observations,definition,{"members":selectors[:-1],"whole":selectors[-1]})

    guidance = ("\nThis entry point is for the registered same-period share function. "
                "Supply a signed share query only. List the requested member selectors then the whole selector. "
                "Only use listed partitions for the question's reporting period.")
    return answer_question(graph,question,client,planner_prompt=PROMPT+guidance,
                           enable_listing=False,query_executor=call)

