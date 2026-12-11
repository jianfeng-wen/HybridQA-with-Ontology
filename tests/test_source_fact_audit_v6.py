from fibo_hybridqa.source_fact_audit_v6 import audit_source_availability


def source(*texts):
    return {'table':{'cells':[{'id':'cell','raw_text':texts[0]}]},
            'paragraphs':[{'id':'p','text':text} for text in texts[1:]]}


def test_complete_required_evidence_is_source_present():
    result=audit_source_availability(source('Average pay 10m','first sports team'),
        ['average pay','10m','first sports team'])
    assert result['status']=='source_present'
    assert not result['missing_required_terms']


def test_related_financial_metric_is_not_treated_as_required_fact():
    result=audit_source_availability(source('highest-earning club with revenue 676m'),
        ['average first-team pay','10m','first sports team'],
        ['highest-earning','revenue'])
    assert result['status']=='semantic_mismatch'
    assert set(result['related_hits'])=={'highest-earning','revenue'}


def test_partial_required_evidence_is_not_silently_promoted():
    result=audit_source_availability(source('average first-team pay'),
        ['average first-team pay','10m','first sports team'])
    assert result['status']=='incomplete_required_evidence'
    assert result['missing_required_terms']==['10m','first sports team']


def test_no_evidence_is_source_absent_and_never_infers():
    result=audit_source_availability(source('an unrelated club paragraph'),
        ['average first-team pay','10m'])
    assert result['status']=='source_absent' and result['matches']==[]
