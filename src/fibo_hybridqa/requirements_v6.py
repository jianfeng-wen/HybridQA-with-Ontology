"""Requirements-to-Schema mappings for the extended TBox policy."""
from typing import Literal

from pydantic import Field, model_validator

from . import sequential_schema_v4 as s
from .coverage_policy_v6 import Coverage, coverage_report, require_valid_references
from .requirements_v2 import Requirements, validate_requirements
from .schema_policy_v6 import Patch, patch_schema
from .temporal_foundation_v6 import RECORD, TemporalBinding, role_properties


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


class IdentityKeyCandidate(s.Strict):
    paths: list[list[str]] = Field(min_length=1)
    scope: Literal['global', 'source']
    reason: str = Field(min_length=1)


class ClassDesign(s.Strict):
    class_id: str
    kind: Literal['entity', 'event', 'association', 'history']
    grain: str = Field(min_length=1)
    owned_properties: list[str]
    history_owner_property: str | None = None
    supersedes_property: str | None = None
    temporal_roles: list[str]
    current_value_policy: Literal['intrinsic', 'derive_from_history', 'not_applicable']
    key_candidates: list[IdentityKeyCandidate] = Field(default_factory=list)
    identity_limitation: str | None = None

    @model_validator(mode='before')
    @classmethod
    def discard_legacy_identity_list(cls, value):
        """Read old proposals without advertising or trusting a duplicate declaration."""
        if isinstance(value, dict) and 'identity_properties' in value:
            return {key: item for key, item in value.items() if key != 'identity_properties'}
        return value


def changed_design_classes(patch):
    return sorted({c['id'] for c in patch.get('classes_upsert', []) if not c['id'].startswith('TimeCore_')}
                  | {p['domain'] for group in ('object_properties_upsert', 'data_properties_upsert')
                     for p in patch.get(group, []) if not p['domain'].startswith('TimeCore_')})


def check_modeling_design(schema, decisions, required_classes=()):
    """Check public design declarations, not inferred functional dependencies or 3NF proofs."""
    parsed = [ClassDesign.model_validate(d).model_dump() for d in decisions]
    classes = {c['id'] for c in schema['classes']}
    props = {p['id']: p for group in ('object_properties', 'data_properties') for p in schema[group]}
    roles = role_properties(schema)
    ids = [d['class_id'] for d in parsed]
    if len(ids) != len(set(ids)) or not set(required_classes) <= set(ids):
        raise ValueError('Modeling design must cover each changed business class exactly once')
    for d in parsed:
        cid = d['class_id']
        if cid not in classes or cid.startswith('TimeCore_'):
            raise ValueError('Modeling design requires a business class: '+cid)
        applicable = {pid for pid, p in props.items() if s.subclass(cid, p['domain'], schema)
                      and not pid.startswith('TimeCore_')}
        if set(d['owned_properties']) != applicable or len(d['owned_properties']) != len(applicable):
            raise ValueError('Declare every owned business property exactly once: '+cid)
        descriptors = {pid for pid in applicable if 'datatype' in props[pid]
                       and props[pid].get('semantic_role') in
                       ('identity_name', 'identity_identifier', 'identity_alias', 'identity_descriptor')}
        if d['kind'] == 'entity' and not descriptors and not (d['identity_limitation'] or '').strip():
            raise ValueError('Entity needs an owned literal Schema property with identity_name/identity_identifier/'
                             'identity_alias/identity_descriptor semantic_role or a justified identity_limitation; '
                             'label is not a Schema attribute: '+cid)
        if d['kind'] == 'entity' and not d['key_candidates'] and not (d['identity_limitation'] or '').strip():
            raise ValueError('Entity design must declare scoped key candidates or explain why identity remains unresolved: '+cid)
        for candidate in d['key_candidates']:
            paths = candidate['paths']
            if len({tuple(path) for path in paths}) != len(paths):
                raise ValueError('Identity candidate needs distinct key components: '+cid)
            for path in paths:
                current = cid
                if not path:
                    raise ValueError('Identity candidate needs nonempty paths: '+cid)
                for index, pid in enumerate(path):
                    prop = props.get(pid)
                    if prop is None or not s.subclass(current, prop['domain'], schema):
                        raise ValueError('Identity candidate path has an unknown/incompatible property: '+cid)
                    if index < len(path)-1:
                        if 'range' not in prop:
                            raise ValueError('Identity candidate path cannot traverse a literal: '+cid)
                        current = prop['range']
            if candidate['scope'] == 'global' and len(paths) == 1 and props[paths[0][-1]].get('semantic_role') in ('identity_name', 'identity_alias'):
                raise ValueError('A name or alias alone cannot establish a global identity key: '+cid)
        expected_roles = set(roles) & applicable
        if set(d['temporal_roles']) != expected_roles or len(d['temporal_roles']) != len(expected_roles):
            raise ValueError('Temporal role design must match owned role properties: '+cid)
        owner = props.get(d['history_owner_property'])
        if d['kind'] == 'history':
            if (not s.subclass(cid, RECORD, schema) or owner is None or owner['id'] not in applicable or 'range' not in owner
                    or owner['range'].startswith('TimeCore_') or s.subclass(owner['range'], cid, schema)):
                raise ValueError('History design requires a QualifiedFact subclass and explicit business owner reference: '+cid)
        elif d['history_owner_property'] is not None:
            raise ValueError('Only history classes declare history_owner_property: '+cid)
        if d['supersedes_property'] is not None:
            prop = props.get(d['supersedes_property'])
            if (d['kind'] != 'history' or prop is None or prop['id'] not in applicable
                    or 'range' not in prop or not s.subclass(cid, prop['range'], schema)):
                raise ValueError('Supersedes must relate compatible history records: '+cid)
        if d['current_value_policy'] == 'derive_from_history' and (d['kind'] != 'entity' or not any(
                p.get('range') == cid and s.subclass(p['domain'], RECORD, schema)
                for p in schema['object_properties'])):
            raise ValueError('Derived current view requires an incoming business record: '+cid)
    return {'passed': True, 'decisions': parsed, 'semantics_verified': False,
            'normal_form_proven': False, 'current_projection_executed': False,
            'identity_scope_reviewed': True, 'identity_semantics_verified': False,
            'identity_descriptor_source': 'schema.data_properties.semantic_role'}


class Draft(s.Strict):
    schema_patch: Patch
    coverage: list[Coverage]
    temporal_bindings: list[TemporalBinding] = Field(default_factory=list)
    modeling_decisions: list[ClassDesign] = Field(default_factory=list)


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
