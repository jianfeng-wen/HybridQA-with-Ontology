from copy import deepcopy

from fibo_hybridqa.candidate.source_scopes import with_source_scopes
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.table_interpretation import compact, number


def graph_source(table, text, cells, *, metric, scope=None):
    source, _, _ = adapt_context({"table": {"uid": "scope", "table": table},
                                  "paragraphs": [{"uid": f"p{i}", "order": i, "text": value}
                                                 for i, value in enumerate(text)], "questions": []}, "dev")
    loc, _ = compact(source)
    dims = [{"id": key, "label": value} for key, value in (("m", metric), ("u", "money"),
                                                          ("c1", "2019"), ("c2", "2018"))]
    if scope:
        dims.append({"id": "s", "label": scope})
    observations = [{"id": k, "cell_id": k, "source_type": "table_cell", "source_id": loc[k]["source_id"],
                     "raw_value": loc[k]["text"], "normalized_value": str(number(loc[k]["text"])),
                     "normalization_factor": "1", "currency": None, "text_links": [], "evidence": [],
                     "bindings": {"metric": ["m"], "period": [k[-2:]], "unit": ["u"], "subject": [],
                                  "category": [], "scope": ["s"] if scope else []}} for k in cells]
    return {"context_id": source["context_id"], "observations": observations, "dimensions": dims}, source


def test_rollup_includes_negative_corporate_reconciliation_and_preserves_amount():
    graph, source = graph_source([["", "2019"], ["Total assets:", ""],
                                  ["AMER", "100"], ["APAC", "20"], ["Corporate and eliminations", "(4)"], ["", "116"]],
                                 ["Information for our reportable segments."],
                                 ["r2c1", "r3c1", "r4c1", "r5c1"], metric="Total assets", scope="reportable segments")
    result, events = with_source_scopes(graph, source)
    total = result["observations"][-1]
    rollup, = result["scope_rollups"]
    assert rollup["members"] == ["r2c1", "r3c1", "r4c1"]
    assert events[0]["cell_id"] == "r5c1"
    assert total["normalized_value"] == "116"
    assert total["bindings"]["scope"] != ["s"]
    assert "partitions" not in result

    inconsistent = deepcopy(graph)
    inconsistent["observations"].pop(1)
    revised, events = with_source_scopes(inconsistent, source)
    assert revised == inconsistent and not events


def test_qualified_period_does_not_replace_the_whole_scope_or_share_cutoff_with_other_year():
    note = ("(1) Transactions with Entity X are summarized through November 30, 2019, "
            "the date after which Entity X is no longer considered a related party.")
    graph, source = graph_source([["", "2019 (1)", "2018"], ["Services", "20", "21"]], [note],
                                 ["r1c1", "r1c2"], metric="Revenue", scope="Related party only")
    graph["observations"][1]["text_links"] = [{"evidence": {"source": "p0", "quote": note}, "applicability": "direct"}]
    result, events = with_source_scopes(graph, source)
    current, prior = result["observations"]
    assert current["bindings"]["scope"] == prior["bindings"]["scope"] == ["s"]
    assert current["bindings"]["period"] == ["c1"]
    qualifier, = current["scope_qualifiers"]
    assert (qualifier["covered_entity"], qualifier["cutoff_date"], qualifier["applicability"]) == (
        "Entity X", "2019-11-30", "subset")
    assert current["text_links"][0]["applicability"] == "subset"
    assert "scope_qualifiers" not in prior and not prior["text_links"]
    assert {e["kind"] for e in events} == {"subset_transaction_cutoff", "removed_out_of_scope_cutoff"}


def test_different_period_note_does_not_count_as_a_counterparty_cutoff():
    graph, source = graph_source([["", "2019 (1)", "2018"], ["Services", "20", "21"]],
                                 ["(1) Adjusted to reflect recast of prior periods."],
                                 ["r1c1", "r1c2"], metric="Revenue", scope="Related party only")
    assert with_source_scopes(graph, source) == (graph, [])

