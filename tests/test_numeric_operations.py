from fibo_hybridqa.qa_operators import execute


def dataset():
    dims = [{"id":"u","label":"amount","unit_kind":"money"},
            {"id":"p","label":"2019"},{"id":"q","label":"2018"},
            {"id":"m","label":"Amount"},{"id":"n","label":"Total"}]
    rows = []
    for name, metric, period, value in (("a","m","p","4"),("b","n","p","10"),("c","m","q","8")):
        rows.append({"id":name,"cell_id":name,"source_id":name,"raw_value":value,
                     "normalized_value":value,"normalization_factor":"1","evidence":[],"text_links":[],
                     "bindings":{"metric":[metric],"period":[period],"unit":["u"]}})
    return {"context_id":"example","dimensions":dims,"observations":rows,"partitions":[
        {"whole":"b","members":["a"],"evidence":[{"source_id":"s","quote":"part"}]}
    ]}


def test_share_requires_verified_membership_and_order():
    graph = dataset()
    selectors = [{"metric":"Amount","period":"2019"},{"metric":"Total","period":"2019"}]
    query = {"operation":"share","selectors":selectors}
    assert execute(graph,query)["answer"]["value"] == "0.4"
    assert execute({**graph,"partitions":[]},query)["failure"]["code"] == "unverified_membership"
    assert execute(graph,{**query,"selectors":selectors[::-1]})["failure"]["code"] == "unverified_membership"


def test_ratio_rejects_zero_denominator_and_different_periods():
    graph = dataset()
    graph["observations"][1]["normalized_value"] = "0"
    selectors = [{"metric":"Amount","period":"2019"},{"metric":"Total","period":"2019"}]
    query = {"operation":"ratio","selectors":selectors}
    assert execute(graph,query)["failure"]["code"] == "zero_denominator"
    selectors[0]["period"] = "2018"
    assert execute(graph,query)["failure"]["code"] == "incompatible_period"


def test_mean_uses_explicit_distinct_periods():
    query = {"operation":"mean","selectors":[{"metric":"Amount","period":"2019"},{"metric":"Amount","period":"2018"}]}
    assert execute(dataset(),query)["answer"]["value"] == "6"

