"""Requirements-to-Schema mappings for the extended TBox policy."""
from . import sequential_schema_v4 as s
from .schema_policy_v6 import Patch, patch_schema
from .requirements_v2 import Requirements, validate_requirements
from .coverage_policy_v6 import Coverage, coverage_report, require_valid_references


def validate_with_evidence_feedback(value,question,material,normalizations=None):
    for need in value['needs']:
        for ev in need['evidence']:
            original=material.get(ev['source_id'])
            if original is None:
                matches=[source_id for source_id,text in material.items() if ev['quote'] in text]
                if len(matches)==1:
                    requested=ev['source_id'];ev['source_id']=matches[0]
                    if normalizations is not None:
                        normalizations.append({'need_id':need['id'],'requested_source_id':requested,
                            'effective_source_id':matches[0],'quote':ev['quote'],'kernel_changed':False})
                    original=material[matches[0]]
                elif len(matches)>1:
                    raise ValueError('Evidence source_id='+ev['source_id']+
                        ' is absent and the exact quote matches multiple sources: '+repr(matches)+
                        '. Choose the correct original source_id.')
            if original is None or ev['quote'] not in original:
                raise ValueError('Non-exact evidence in need '+need['id']+': source_id='+ev['source_id']+
                    '; rejected_quote='+repr(ev['quote'])+'; exact_original='+repr(original)+
                    '. Copy a literal substring from exact_original without rewriting names, spaces or punctuation; do not change the source text.')
    return validate_requirements(value,question,material)


def analyze(client,prompt,task,question,source,cache):
    from .domain_kernel_v6 import domain_sample as sampled_source
    normalizations=[]
    result=s.invoke(client,prompt,{'task_description':task,
        'round_sample':{'question':question,'sampled_source':sampled_source(source)}},Requirements,
        lambda v:validate_with_evidence_feedback(v,question,s.source_material(source),normalizations),cache)
    if normalizations:
        from pathlib import Path
        cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
        s.save(cache/('evidence-source-normalizations-'+result[1]+'.json'),normalizations)
    return result


class Draft(s.Strict):
    schema_patch: Patch
    coverage: list[Coverage]


class Repair(s.Strict):
    schema_patch: Patch
    function_patch: s.FunctionPatch
    requirement_coverage: list[Coverage]


def validate_draft(value,previous,requirements,material,sample):
    value=Draft.model_validate(value).model_dump()
    schema=patch_schema(previous,value['schema_patch'],material,sample)
    report=coverage_report(requirements,schema,value['coverage'])
    require_valid_references(report)
    return value
