import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import audit_build_repeatability_v1 as audit


def test_classify_distinguishes_protocol_request_and_sampling_variance():
    assert audit.classify(True,True,False)=='protocol_or_input_mismatch'
    assert audit.classify(False,False,True)=='request_identity_mismatch'
    assert audit.classify(True,True,True)=='identical'
    assert audit.classify(True,False,True)=='sampling_variance'


def test_manifest_compatibility_checks_protocol_and_implementation_fields():
    left={'source_train':'train','indices':[1],'scope':'build','question_or_gold_sent_to_build':False,
        'compose_agent_repair_judge_executed':False,'model_roles':{'main':{'temperature':0}},
        'implementation_sha256':{'build':['a']},'archived_question_ids':[],
        'rows':[{'sequence':1,'schema_sha256':'s'}]}
    right={**left,'model_roles':{'main':{'temperature':1}}}
    result=audit.manifest_compatibility(left,right)
    assert result['model_roles'] is False
    assert result['indices'] is True


def test_compare_question_requires_matching_schema_before_sampling_claim():
    left={'sequence':1,'question_id':'q','schema_sha256':'a','build_request_key':'same',
        'critical_count':0,'retained_item_count':10,'quarantine_item_count':1,
        'passed_probe_count':1,'probe_count':1}
    right={**left,'schema_sha256':'b'}
    row=audit.compare_question(left,right,{'entities':[]},{'entities':[{'id':'E'}]})
    assert row['cause']=='protocol_or_input_mismatch'
