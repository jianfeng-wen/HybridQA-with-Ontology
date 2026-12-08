import pytest
from decimal import Decimal
from fibo_hybridqa.table_interpretation import number, validate, build_record, compact
from fibo_hybridqa.schema_workflow import digest, schema_draft


def fixture():
    source = {"context_id":"example","table":{"uid":"x","row_lengths":[2,2,2],"cells":[
        {"id":"year","row":0,"column":1,"raw_text":"2020"},
        {"id":"metric","row":1,"column":0,"raw_text":"Sales"},
        {"id":"value","row":1,"column":1,"raw_text":"(1,250)"},
        {"id":"unit","row":2,"column":0,"raw_text":"$ in thousands"}]},
        "paragraphs":[{"id":"policy","order":1,"text":"Certain products have a special policy."}]}
    dimensions = [
        {"id":"m","kind":"metric","label":"Sales","evidence":[{"source":"r1c0","quote":"Sales"}],"unit_kind":None,"scale":None},
        {"id":"p","kind":"period","label":"2020","evidence":[{"source":"r0c1","quote":"2020"}],"unit_kind":None,"scale":None},
        {"id":"u","kind":"unit","label":"$ in thousands","evidence":[{"source":"r2c0","quote":"$ in thousands"}],"unit_kind":"money","scale":1000}]
    result={"dimensions":dimensions,"cells":[
        {"cell_id":"r0c1","classification":"header","dimension_ids":[],"reason":"year"},
        {"cell_id":"r1c1","classification":"observation","dimension_ids":["m","p","u"],"reason":"value"}],
        "text_links":[{"cell_ids":["r1c1"],"relation":"policy","applicability":"subset",
                      "evidence":{"source":"p0","quote":"Certain products"},"reason":"subset only"}]}
    return source,result


def test_signed_number_and_missing_value():
    assert number("(1,250)") == -1250
    assert number("US$ 20") == 20
    for raw in ("-", "1,23", "12*"):
        with pytest.raises(ValueError):
            number(raw)


@pytest.mark.parametrize("raw", ["$ (50.5)", "£(50.5)", "€ (50.5)", "($ 50.5)"])
def test_currency_symbol_and_accounting_parentheses(raw):
    assert number(raw) == Decimal("-50.5")


def test_complete_coverage_and_exact_evidence():
    source,result=fixture()
    validate(result,source)
    result["cells"].pop(0)
    with pytest.raises(ValueError,match="candidate once"):
        validate(result,source)
    source,result=fixture()
    result["dimensions"][0]["evidence"][0]["quote"]="Profits"
    with pytest.raises(ValueError,match="Unsupported evidence"):
        validate(result,source)


def test_build_blocks_missing_unit_and_keeps_subset_link():
    source,result=fixture()
    schema=schema_draft([],[],"https://example.org/test/")
    record={"source":source,"source_sha256":digest(source),"interpretation":result}
    observations,report,graph=build_record(record,schema)
    assert len(observations)==1
    assert observations[0]["normalized_value"]=="-1250000"
    assert observations[0]["text_links"][0]["applicability"]=="subset"
    assert any(i["code"]=="limited_text_link" for i in report["issues"])
    result["cells"][1]["dimension_ids"].remove("u")
    observations,report,graph=build_record(record,schema)
    assert not observations
    assert any(i["code"]=="ambiguous_unit" for i in report["issues"])


def test_scale_needs_own_unit_evidence():
    source,result=fixture()
    result["dimensions"][2]["scale"]=1000000
    record={"source":source,"source_sha256":digest(source),"interpretation":result}
    observations,report,_=build_record(record,schema_draft([],[],"https://example.org/test/"))
    assert not observations
    assert any(i["code"]=="unsupported_scale" for i in report["issues"])


def test_space_normalization_preserves_source_quote():
    source,result=fixture()
    source["paragraphs"][0]["text"]="Certain\u00a0products have a special policy."
    checked=validate(result,source)
    assert checked["text_links"][0]["evidence"]["quote"]=="Certain\u00a0products"


def test_ranges_and_missing_values_are_reported():
    source,result=fixture()
    source["table"]["cells"].extend([
        {"id":"range","row":3,"column":1,"raw_text":"2.95% to 3.20%"},
        {"id":"missing","row":4,"column":1,"raw_text":"N/A"}])
    record={"source":source,"source_sha256":digest(source),"interpretation":result}
    _,report,_=build_record(record,schema_draft([],[],"https://example.org/test/"))
    assert {"unsupported_range","missing_value"} <= {i["code"] for i in report["issues"]}

