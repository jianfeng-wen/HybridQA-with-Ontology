"""Preserve first pass and recheck selected modeling-role ambiguities."""
from fibo_hybridqa.alignment_workbench import Workbench,ROOT,read,save,sha,Decision,protocol,ModelClient,SIMPLE_PROMPT

CONCERNS={
    'Segment':'A financial reporting segment may be a geographic or product reporting aggregation, not a legally/organizationally constituted division. Does Division truly subsume every instance allowed by the source definition? Distinguish a useful association from formal subsumption.',
    'PayablesObservation':'Check whether the source is a monetary value, a contextual observation record or both. The source has line-item/year/amount keys. Does ObservedValue support that modeling role and restrictions? Do not infer subsumption from the word observation alone.',
    'observationForReportingYear':'hasCalendarPeriod may specifically support calculation of a calendar-specified date, not any observation-to-reporting-year relation. Check the full target definition, parents and domain/range before calling it broader.',
    'changeObservationFromYear':'Compare base/earlier period against the precise meaning and domain/range of hasRelativeComparativePeriod. The source counterpart changeObservationToYear refers to the later period; the two roles must not be silently collapsed.',
    'changeObservationToYear':'The source points to the LATER period; the selected target may designate the relative comparison baseline, typically the PRIOR period. Is there a role reversal? Merely sharing the word comparison does not establish subproperty inclusion.',
    'reportingDateValue':'The source datatype is date, while hasDateValue may use xsd:string. Semantic date content and identical OWL datatype are different. Check whether adoption requires a representation/datatype change rather than an immediately usable subproperty.',
    'sumObservationIncludes':'Check whether the sum observation is established to be a collection under the target domain/parent requirements, rather than assuming aggregation implies collection membership. Missing target domain declarations alone prove neither compatibility nor incompatibility.'
}


def run():
    w=Workbench(ROOT/'configs/alignment_workbench_new35_v5.json');w.unchanged();out=w.paths['output']
    first=read(out/'simple_review.json');assert len(first['items'])==199
    rows={r['schema_id']:r for r in read(out/'candidates.json')};prior={r['schema_id']:r for r in first['items']}
    requests=[]
    for sid,concern in CONCERNS.items():
        if prior[sid]['selected_iri']:
            requests.append({'schema_id':sid,'concern':concern,'candidate_set':rows[sid],'prior_decision':prior[sid]})
    metadata={'input_hashes':w.input_hashes,'first_pass_sha256':sha(out/'simple_review.json'),
        'candidates_sha256':sha(out/'candidates.json'),'selection_basis':'Selected pairs with explicit role, direction, datatype or structural ambiguity; not a gold audit.'}
    save(out/'recheck_requests.json',{**metadata,'items':requests})
    client=ModelClient(w.environment());results=[]
    try:
        for packet in requests:
            row=packet['candidate_set'];sid=packet['schema_id']
            def validate(d):
                offered={c['term']['iri']:c for c in row['candidates']}
                if d['relation'] in ('none','uncertain'):
                    if d['selected_iri'] is not None:raise ValueError('Nonselection must use null')
                elif d['selected_iri'] not in offered or offered[d['selected_iri']]['term']['deprecated']:
                    raise ValueError('Invalid target')
                if not set(d['source_evidence_ids'])<={e['source_id'] for e in row['element']['evidence']}:raise ValueError('Invalid source evidence')
                return d
            prompt=SIMPLE_PROMPT+'\nReassess the stated concrete ambiguity. Do not assume the first answer or the concern is correct. Preserve precise source/target roles. Missing domain/range declarations alone are not proof of compatibility or conflict. Never force a selection.'
            value,key=protocol.invoke(client,prompt,packet,Decision,validate,out/'api_cache_recheck')
            results.append({'schema_id':sid,**value,'request_key':key,'approved':False,'origin':'targeted recheck, not approved mapping',
                'prior_relation':prior[sid]['relation'],'concern':packet['concern']})
            save(out/'rechecks.json',{**metadata,'model':client.env['OPENAI_MODEL'],'items':results})
            print(sid+': '+prior[sid]['relation']+' -> '+value['relation'],flush=True)
    finally:client.close()


if __name__=='__main__':run()
