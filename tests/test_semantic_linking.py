import copy
import pytest
from fibo_hybridqa.semantic_linking import payload, validate_result


def source():
    return {"context_id":"x","table":{"uid":"t","row_lengths":[2],"cells":[{"id":"c1","row":0,"column":0,"raw_text":"Revenue"},{"id":"c2","row":0,"column":1,"raw_text":"120"}]},"paragraphs":[{"id":"p1","order":1,"text":"Revenue is measured in million dollars."}],"answer":"SECRET"}


def result():
    return {"mentions":[{"id":"a","label":"Revenue","semantic_role":"metric","structural_role":"row_header","period_kind":None,"interpretation_reason":"Names measured amount","origin":"table","evidence":[{"source_id":"c1","quote":"Revenue"}]},{"id":"b","label":"million dollars","semantic_role":"unit","structural_role":"body","period_kind":None,"interpretation_reason":"Names currency magnitude","origin":"text","evidence":[{"source_id":"p1","quote":"million dollars"}]}],"links":[{"source_mention":"b","target_mention":"a","relation":"unit_scope_candidate","evidence":[{"source_id":"p1","quote":"million dollars"},{"source_id":"c1","quote":"Revenue"}],"rationale":"Explicit sentence identifies the metric and unit","certainty":"explicit","applicability":"explicit_target"}],"uncertainties":[]}


def test_evidence_links_and_gold_allowlist():
    assert "SECRET" not in str(payload(source()))
    assert len(validate_result(source(),result())["links"])==1


@pytest.mark.parametrize("change",["quote","endpoint","origin","direction","roles","duplicate"])
def test_reject_ungrounded_or_incompatible_results(change):
    d=result()
    if change=="quote":d["mentions"][1]["evidence"][0]["quote"]="billion dollars"
    if change=="endpoint":d["links"][0]["target_mention"]="missing"
    if change=="origin":d["mentions"][0]["origin"]="text"
    if change=="direction":d["links"][0]["source_mention"],d["links"][0]["target_mention"]="a","b"
    if change=="roles":d["links"][0]["relation"]="same_metric_candidate"
    if change=="duplicate":d["mentions"].append(copy.deepcopy(d["mentions"][0]))
    with pytest.raises(ValueError):validate_result(source(),d)



def test_independent_structure_and_policy_semantics():
    d=result()
    d['mentions'][1]['semantic_role']='measurement_basis'
    d['links'][0]['relation']='policy_explains_candidate'
    assert validate_result(source(),d)['mentions'][1]['structural_role']=='body'
    d['links'][0]['relation']='footnote_explains_candidate'
    with pytest.raises(ValueError):validate_result(source(),d)


def test_period_subtype_required_and_only_for_period():
    d=result();d['mentions'][0]['period_kind']='time_point'
    with pytest.raises(ValueError):validate_result(source(),d)
    d=result();d['mentions'][0]['semantic_role']='period'
    with pytest.raises(ValueError):validate_result(source(),d)
    d['mentions'][0]['period_kind']='unknown';d['links']=[]
    assert validate_result(source(),d)['mentions'][0]['period_kind']=='unknown'


def test_asset_category_same_role_check():
    d=result()
    for m in d['mentions']:m['semantic_role']='asset_category'
    d['links'][0]['relation']='same_asset_category_candidate'
    assert validate_result(source(),d)['links']
    d['mentions'][0]['semantic_role']='metric'
    with pytest.raises(ValueError):validate_result(source(),d)


def test_quarantine_rejects_bad_links_without_losing_valid_mentions():
    from fibo_hybridqa.semantic_linking import validate_with_quarantine
    d=result();bad=copy.deepcopy(d['links'][0]);bad['target_mention']='missing'
    d['links'].append(bad)
    accepted,rejected=validate_with_quarantine(source(),d)
    assert len(accepted['mentions'])==2 and len(accepted['links'])==1
    assert len(rejected)==1 and 'Unknown link endpoint' in rejected[0]['reason']
    d['mentions'][0]['evidence'][0]['quote']='fabricated'
    with pytest.raises(ValueError):validate_with_quarantine(source(),d)
