"""Automatic records-boundary decomposition for newly admitted functions."""
from copy import deepcopy

from . import sequential_schema_v4 as s
from .function_catalog_policy_v6 import check_proposal,exercise,select_catalog
from .grounding_patterns_v6 import classify_grounding,summarize_grounding
from .oak_runtime_v6 import run_function
from .pipeline_decomposition_v6 import split_pipeline


def _arguments(record):
    value=record.get('arguments')
    if isinstance(value,dict):return deepcopy(value)
    value=(record.get('parameter_extraction') or {}).get('arguments')
    return deepcopy(value) if isinstance(value,dict) else None


def _equivalent(left,right):
    def value(item):
        return item[0] if isinstance(item,list) and len(item)==1 else item
    return value(left)==value(right)


def candidate_for_record(function,record,schema,graph,library_ids,prepared=False):
    arguments=_arguments(record)
    if arguments is None:return None
    try:baseline=run_function(function,arguments,schema,graph,prepared=prepared)
    except (ValueError,KeyError,TypeError,IndexError,ArithmeticError):return None
    if not baseline['value']:return None
    candidates=[]
    for index,step in enumerate(function['steps'][:-1]):
        suffix=s.digest([function['id'],step['id']])[:8]
        helper_id=function['id']+'_records_'+suffix
        downstream_id=function['id']+'_down_'+suffix
        if helper_id in library_ids or downstream_id in library_ids:continue
        try:helper,downstream=split_pipeline(
            function,step['id'],helper_id,downstream_id,schema)
        except ValueError:continue
        helper_names={p['name'] for p in helper['parameters']}
        helper_args={key:value for key,value in arguments.items() if key in helper_names}
        downstream_names={p['name'] for p in downstream['parameters']}-{'input_records'}
        try:
            helper_result=run_function(helper,helper_args,schema,graph,prepared=prepared)
            if not helper_result['value']:continue
            downstream_args={'input_records':helper_result['value'],
                **{key:value for key,value in arguments.items() if key in downstream_names}}
            downstream_result=run_function(downstream,downstream_args,schema,graph,prepared=prepared)
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError):continue
        if not _equivalent(baseline['value'],downstream_result['value']):continue
        helper_pattern=classify_grounding(helper);downstream_pattern=classify_grounding(downstream)
        simple=sum(helper_pattern['pattern']==mode for mode in ('specialization','adaptation'))
        simple+=sum(downstream_pattern['pattern']==mode for mode in ('specialization','adaptation'))
        max_steps=max(len(helper['steps']),len(downstream['steps']))
        candidates.append({'boundary':step['id'],'helper':helper,'downstream':downstream,
            'arguments':arguments,'helper_args':helper_args,'downstream_args':downstream_args,
            'baseline_value':baseline['value'],'decomposed_value':downstream_result['value'],
            'simple_pattern_count':simple,'max_decomposed_steps':max_steps,
            'step_reduction':1-max_steps/len(function['steps']),
            'pattern_modes':[helper_pattern['pattern'],downstream_pattern['pattern']]})
    if not candidates:return None
    return max(candidates,key=lambda row:(row['simple_pattern_count'],
        row['step_reduction'],-row['max_decomposed_steps']))


def decompose_admitted(library,records,schema,graph,material,client,question,cache,*,keep_original=False):
    current={fn['id']:deepcopy(fn) for fn in library}
    current_records=deepcopy(records);reports=[]
    for function_id in list(current):
        function=current[function_id]
        if len(function['steps'])<4:continue
        if keep_original and any(fid.startswith(function_id + '_records_') for fid in current):
            continue
        accepted=[record for record in current_records
            if record.get('function_id')==function_id and record.get('status')=='passed'
            and record.get('definition_sha256')==s.digest(function)]
        chosen=None
        for record in accepted:
            candidate=candidate_for_record(function,record,schema,graph,set(current))
            if candidate and (chosen is None or
                    (candidate['simple_pattern_count'],candidate['step_reduction'])>
                    (chosen['simple_pattern_count'],chosen['step_reduction'])):
                chosen=candidate
        if chosen is None:
            reports.append({'function_id':function_id,'status':'retained_pipeline',
                'reason':'no_valid_records_boundary'})
            continue
        proposal={'upsert':[chosen['helper'],chosen['downstream']],
            'remove_ids':[function_id],'rationale':'automatic records-boundary decomposition',
            'tests':[
                {'function_id':chosen['helper']['id'],'arguments':chosen['helper_args'],
                 'purpose':'automatic records helper','answers_question':False,'expectation':'nonempty'},
                {'function_id':chosen['downstream']['id'],'arguments':chosen['downstream_args'],
                 'purpose':'automatic downstream equivalence','answers_question':True,
                 'expectation':'nonempty'}]}
        try:
            checked=check_proposal([function],proposal,schema,material)
            new_records=exercise(client,question,schema,graph,
                [chosen['helper'],chosen['downstream']],checked['tests'],cache)
            available,catalog=select_catalog([function],checked,
                [chosen['helper'],chosen['downstream']],new_records,schema,material)
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
            reports.append({'function_id':function_id,'status':'retained_pipeline',
                'reason':'admission_failed','error':str(error)[:1200],
                'candidate':{key:chosen[key] for key in
                    ('boundary','step_reduction','simple_pattern_count','pattern_modes')}})
            continue
        accepted_ids=set(catalog.get('accepted_upsert_ids',[]))
        if accepted_ids!={chosen['helper']['id'],chosen['downstream']['id']}:
            reports.append({'function_id':function_id,'status':'retained_pipeline',
                'reason':'not_both_admitted','accepted_upsert_ids':sorted(accepted_ids)})
            continue
        if not keep_original:
            del current[function_id]
        current[chosen['helper']['id']]=chosen['helper']
        current[chosen['downstream']['id']]=chosen['downstream']
        current_records=[record for record in current_records
            if keep_original or record.get('function_id')!=function_id]
        current_records.extend(new_records)
        reports.append({'function_id':function_id,'status':'decomposed','retained_original':keep_original,
            'boundary':chosen['boundary'],'helper_id':chosen['helper']['id'],
            'downstream_id':chosen['downstream']['id'],
            'step_reduction':chosen['step_reduction'],
            'original_steps':len(function['steps']),
            'max_decomposed_steps':chosen['max_decomposed_steps'],
            'pattern_modes':chosen['pattern_modes'],
            'accepted_upsert_ids':sorted(accepted_ids)})
    return ([current[key] for key in sorted(current)],current_records,
        {'version':'auto-decomposition-catalog-v1','uses_gold':False,
         'uses_reference_answer':False,'records':reports,
         'decomposed_count':sum(row['status']=='decomposed' for row in reports),
         'retained_count':sum(row['status']=='retained_pipeline' for row in reports)})
