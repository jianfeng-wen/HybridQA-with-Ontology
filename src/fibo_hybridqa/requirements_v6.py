"""Requirements-to-Schema mappings for the extended TBox policy."""
from . import sequential_schema_v4 as s
from .schema_policy_v6 import Patch, patch_schema
from .requirements_v2 import Requirements, validate_requirements
from .coverage_policy_v6 import Coverage, coverage_report, require_valid_references


def validate_with_evidence_feedback(value,question,material):
    for need in value['needs']:
        for ev in need['evidence']:
            original=material.get(ev['source_id'])
            if original is None or ev['quote'] not in original:
                raise ValueError('Non-exact evidence in need '+need['id']+': source_id='+ev['source_id']+
                    '; rejected_quote='+repr(ev['quote'])+'; exact_original='+repr(original)+
                    '. Copy a literal substring from exact_original without rewriting names, spaces or punctuation; do not change the source text.')
    return validate_requirements(value,question,material)


def analyze(client,prompt,task,question,source,cache):
    from .hybridqa_data import sampled_source
    return s.invoke(client,prompt,{'task_description':task,
        'round_sample':{'question':question,'sampled_source':sampled_source(source)}},Requirements,
        lambda v:validate_with_evidence_feedback(v,question,s.source_material(source)),cache)


class Draft(s.Strict):
    schema_patch: Patch
    coverage: list[Coverage]


class Repair(s.Strict):
    schema_patch: Patch
    function_patch: s.FunctionPatch
    graph_feedback: list[str]
    requirement_coverage: list[Coverage]


def validate_draft(value,previous,requirements,material,sample):
    value=Draft.model_validate(value).model_dump()
    schema=patch_schema(previous,value['schema_patch'],material,sample)
    report=coverage_report(requirements,schema,value['coverage'])
    require_valid_references(report)
    return value
