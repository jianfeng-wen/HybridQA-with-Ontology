import pytest
from fibo_hybridqa.scoped_review import validate


def test_scaled_unit_requires_a_cited_matching_scale():
    concept = {"concept_id":"u", "semantic_role":"unit", "evidence":[{"source_id":"cell"}],
               "candidate_iris":["Currency"]}
    locations = {"cell":"$", "header":"In thousands"}
    item = {"concept_id":"u", "status":"reference", "purpose":"unit_model", "iri":"Currency",
            "covered":"货币", "qualifiers":["币种未知"], "multiplier":1000, "scale_evidence_id":"header",
            "evidence_ids":["cell","header"], "rationale":"列头给出货币符号，表头给出倍率"}
    assert validate({"items":[item]}, [concept], locations)[0]["multiplier"] == 1000
    for changes in ({"multiplier":1000000}, {"iri":"Other"}, {"evidence_ids":["header"]},
                    {"status":"component_only"}, {"status":"uncertain"}):
        with pytest.raises(ValueError):
            validate({"items":[{**item, **changes}]}, [concept], locations)

