from copy import deepcopy

import pytest

from fibo_hybridqa.construction_judge import apply, propose


def sample():
    rows = [["In thousands","2019"],["Land","10"],["Buildings","20"],
            ["Total property and equipment, gross","30"],["Less accumulated depreciation","-4"]]
    source = {"context_id":"ppe","table":{"uid":"ppe","row_lengths":[2]*5,"cells":[
        {"id":f"{r}:{c}","row":r,"column":c,"raw_text":text}
        for r,row in enumerate(rows) for c,text in enumerate(row)]},"paragraphs":[
            {"id":"heading","order":1,"text":"Property and Equipment"}
        ]}
    dims = [
        {"id":"period","kind":"period","label":"2019","evidence":[{"source":"r0c1","quote":"2019"}],"unit_kind":None,"scale":None},
        {"id":"unit","kind":"unit","label":"In thousands","evidence":[{"source":"r0c0","quote":"In thousands"}],
         "unit_kind":"money","scale":1000}
    ]
    cells = [{"cell_id":"r0c1","classification":"header","dimension_ids":["period"],"reason":"year"}]
    for r in range(1,len(rows)):
        dims.append({"id":f"m{r}","kind":"metric","label":rows[r][0],
                     "evidence":[{"source":f"r{r}c0","quote":rows[r][0]}],"unit_kind":None,"scale":None})
        cells.append({"cell_id":f"r{r}c1","classification":"observation",
                      "dimension_ids":[f"m{r}","period","unit"],"reason":"amount"})
    return {"source":source,"interpretation":{"dimensions":dims,"cells":cells,"text_links":[]}}


def test_proposal_applies_to_details_and_leaves_total_and_depreciation_intact():
    record = sample()
    plan = propose(record)["plan"]
    revised, audit = apply(record,plan)
    assert [c["cell_id"] for c in audit["applied_changes"]] == ["r1c1","r2c1"]
    assert revised["interpretation"]["cells"][3:] == record["interpretation"]["cells"][3:]
    assert propose(revised)["reason"] == "components_already_share_a_metric"


def test_recomputed_layout_blocks_an_injected_depreciation_item():
    record = sample()
    plan = deepcopy(propose(record)["plan"])
    plan["changes"].append({**plan["changes"][0],"cell_id":"r4c1"})
    with pytest.raises(ValueError,match="component_set_mismatch"):
        apply(record,plan)

