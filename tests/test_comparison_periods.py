from fibo_hybridqa.candidate.comparison_periods import with_comparison_periods
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.table_interpretation import compact, number


def view(headers, values):
    source, _, _ = adapt_context({"table": {"uid": "variance", "table": [headers, values]},
                                  "paragraphs": [], "questions": []}, "dev")
    loc, _ = compact(source)
    dimensions = [{"id": "m", "label": "Expense"}, {"id": "u", "label": "Money", "unit_kind": "money"},
                  {"id": "pct", "label": "Percent", "unit_kind": "percent"}]
    rows = []
    for col, (header, raw) in enumerate(zip(headers[1:], values[1:], strict=True), 1):
        if raw == "—":
            continue
        key, period = f"r1c{col}", f"period{col}"
        dimensions.append({"id": period, "label": header, "evidence": [{"source": f"r0c{col}", "quote": header}]})
        factor = "0.01" if "%" in raw else "1"
        normalized = number(raw).scaleb(-2 if factor == "0.01" else 0)
        rows.append({"id": key, "cell_id": key, "source_type": "table_cell", "source_id": loc[key]["source_id"],
                     "raw_value": raw, "normalized_value": str(normalized), "normalization_factor": factor,
                     "currency": None, "bindings": {"metric": ["m"], "unit": ["pct" if factor == "0.01" else "u"],
                                                     "period": [period], "subject": [], "category": [], "scope": []}})
    return {"context_id": source["context_id"], "dimensions": dimensions, "observations": rows}, source


def test_comparison_uses_both_years_and_leaves_ordinary_values_untouched():
    graph, source = view(["", "2019", "2018", "2017", "Variance in Dollars", "Variance in Percent"],
                         ["R&D", "6577", "6332", "6059", "245", "4%"])
    result, events = with_comparison_periods(graph, source)
    assert result["observations"][:3] == graph["observations"][:3]
    assert [row["kind"] for row in events] == ["absolute_change", "relative_change"]
    for e in events:
        assert e["method"] == "observed_values_reconcile"
        assert (e["comparison"]["year"], e["base"]["year"]) == ("2019", "2018")
        assert e["operand_cells"] == ["r1c1", "r1c2"]


def test_plain_change_does_not_select_between_multiple_reconciling_pairs():
    graph, source = view(["", "2019", "2018", "2017", "Change"], ["Revenue", "110", "105", "100", "5"])
    _, events = with_comparison_periods(graph, source)
    assert events[0]["status"] == "unresolved"
    assert events[0]["comparison"] is None and events[0]["base"] is None


def test_explicit_header_supplies_periods_without_assuming_a_dash_is_zero():
    graph, source = view(["", "2019", "2018", "Change from 2018 to 2019"], ["Revenue", "100", "—", "100"])
    _, events = with_comparison_periods(graph, source)
    record, = events
    assert record["method"] == "explicit_ordered_header"
    assert (record["comparison"]["year"], record["base"]["year"]) == ("2019", "2018")
    assert not record["value_reconciled"]


def test_unordered_pair_in_change_column_remains_pending_without_direction():
    graph, source = view(["", "Change between 2019 and 2018"], ["R&D", "245"])
    _, events = with_comparison_periods(graph, source)
    assert events[0]["status"] == "unresolved"
    assert events[0]["unordered_years"] == ["2018", "2019"]

