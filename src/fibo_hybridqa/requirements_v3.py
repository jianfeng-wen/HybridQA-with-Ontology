"""Requirements-to-Schema mappings for the extended TBox policy."""
from . import sequential_schema_v4 as s
from .schema_policy_v3 import Patch, patch_schema, qb_packet
from .requirements_v2 import Coverage, coverage_report, Requirements, validate_requirements


def analyze(client,prompt,task,question,source,cache):
    from .hybridqa_data import sampled_source
    return s.invoke(client,prompt,{'task_description':task,'qb_vocabulary':qb_packet(),
        'round_sample':{'question':question,'sampled_source':sampled_source(source)}},Requirements,
        lambda v:validate_requirements(v,question,s.source_material(source)),cache)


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
    if any(c['status']=='invalid_binding' for c in report['checks']):raise ValueError('Invalid requirement-to-TBox binding')
    return value
