from fibo_hybridqa.candidate.annual_period_bindings import with_annual_period_bindings


def test_merged_years_split_without_rebinding_comparison_or_claiming_amount_changes():
    columns = [
        ["", "Years Ended December 31,", "", "% Change", "Adjustment"],
        ["", "2019 (1)", "2018(2)(3)", "2019", "2018"],
        ["Net income", "10", "9", "11%", "2"],
    ]
    cells = [{"row": r, "column": c, "id": f"r{r}c{c}", "raw_text": raw}
             for r, row in enumerate(columns) for c, raw in enumerate(row)]
    source = {"context_id": "report", "table": {"cells": cells}, "paragraphs": []}
    shared = {"kind": "period", "id": "annual", "label": "Years Ended December 31,",
              "evidence": [{"source": "r0c1", "quote": "Years Ended December 31,"}]}
    observations = [
        {"id": f"obs{c}", "cell_id": f"r2c{c}", "raw_value": raw, "bindings": {"period": ["annual"]}}
        for c, raw in enumerate(columns[2]) if c
    ]
    graph = {"context_id": "report", "dimensions": [shared], "observations": observations}
    result, events = with_annual_period_bindings(graph, source, {"cells": []})
    assert [(e["cell_id"], e["year"]) for e in events if e["status"] == "rebound"] == [
        ("r2c1", "2019"), ("r2c2", "2018"),
    ]
    assert result["observations"][2:] == observations[2:]
    assert result["observations"][0]["raw_value"] == "10"
    assert result["dimensions"][-1]["evidence"] == [
        {"source": "r1c2", "quote": "2018(2)(3)"}, {"source": "r0c1", "quote": "Years Ended December 31,"},
    ]
