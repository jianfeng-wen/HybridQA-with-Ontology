"""Requirements-to-Schema mappings for the extended TBox policy."""
from pydantic import Field

from . import sequential_schema_v4 as s
from .coverage_policy_v6 import Coverage, coverage_report, require_valid_references
from .requirements_v2 import Requirements, validate_requirements
from .schema_policy_v6 import Patch, patch_schema
from .temporal_foundation_v6 import TemporalBinding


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


def analyze(client,prompt,task,question,source,cache,*,domain_spec=None):
    from .domain_kernel_v6 import domain_sample as sampled_source
    normalizations=[]
    payload={'task_description':task,'round_sample':{'question':question,'sampled_source':sampled_source(source)}}
    def validate(v):
        return validate_with_evidence_feedback(v,question,s.source_material(source),normalizations)
    if domain_spec is None:
        result=s.invoke(client,prompt,payload,Requirements,validate,cache)
    else:
        from . import domain_requirements_v6 as domain
        payload['domain_spec']=domain_spec
        intent,_=s.invoke(client,domain.INTENT,{'question':question},domain.Intent,
                          lambda v:domain.validate_intent(v,question),cache)
        payload['question_intent']=intent
        raw_matches=domain.numeric_matches(source,question)
        view,matches,refs=domain.reference_view(payload['round_sample']['sampled_source'],source,raw_matches)
        payload['round_sample']['sampled_source']=view
        payload['numeric_matches']=matches
        prompt='\n'.join(line for line in prompt.splitlines() if not line.startswith(
            ('- Cite 1-2 exact source_id/quote','- task_scope','- query_slots','- reasoning_pattern')))
        result=s.invoke(client,prompt+domain.GUIDANCE+domain.GROUND,payload,domain.local_contract(refs),
                        lambda v:domain.validate_local(v,validate,question,intent,refs),cache)
        visible={(m['row'],m['column']) for m in matches}
        result[0]['competency']['numeric_candidates']=domain.numeric_candidates(
            source,[m for m in raw_matches if (m['row'],m['column']) in visible])
        result[0]['competency']['support_review']=domain.supplement(client,cache,source,result[0],view,refs)
    if normalizations:
        from pathlib import Path
        cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
        s.save(cache/('evidence-source-normalizations-'+result[1]+'.json'),normalizations)
    return result


class Draft(s.Strict):
    schema_patch: Patch
    coverage: list[Coverage]
    temporal_bindings: list[TemporalBinding] = Field(default_factory=list)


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
