from fibo_hybridqa.judge import observation_selector
from fibo_hybridqa.list_retrieval import enumerate_candidates, listing_graph
from fibo_hybridqa.qa_operators import execute


def graph():
    dims = [{"id":"s","label":"Net Sales"},{"id":"pct","label":"% of Total"},
            {"id":"m","label":"dollars","unit_kind":"money"},
            {"id":"u","label":"percent","unit_kind":"percent"},{"id":"p","label":"2019"},
            *[{"id":key,"label":label} for key,label in [("a","APAC"),("b","EMEA"),("t","Total")]]]
    rows = []
    for i, (metric, unit, category) in enumerate(
            [("s","m","a"),("s","m","b"),("pct","u","a"),("pct","u","b"),("s","m","t")]):
        raw = str(i+1)
        rows.append({"id":f"o{i}","cell_id":f"r{i}c1","source_id":f"cell{i}","raw_value":raw,
                     "normalized_value":raw,"normalization_factor":"1","evidence":[],
                     "bindings":{"metric":[metric],"unit":[unit],"period":["p"],"category":[category]}})
    return {"context_id":"fixture","dimensions":dims,"observations":rows}


def test_category_retrieval_does_not_reward_excluded_metrics():
    candidates, listing = enumerate_candidates(graph(),"List 2019 net sales. Exclude the total and percentage rows.",None,2)
    assert {c["observation_id"] for c in candidates} == {"o0","o1"}
    assert listing["complete"]
    _, smaller = enumerate_candidates(graph(),"List 2019 net sales. Exclude the total and percentage rows.",None,1)
    assert smaller["eligible_count"] == 2 and not smaller["complete"]


def test_operator_preserves_line_items_and_rejects_partial_or_mixed_units():
    data = graph()
    candidates, listing = enumerate_candidates(data,"List 2019 net sales.",None,4)
    view = listing_graph(data,candidates,listing)
    labels = {d["id"]:d["label"] for d in data["dimensions"]}
    selectors = [observation_selector(row,labels) for row in view["observations"]]
    query = {"operation":"list_observations","selectors":selectors}
    answer = execute(view,query)["answer"]
    assert [(v["category"],v["value"],v["source_id"]) for v in answer["value"]] == [
        ("APAC","1","cell0"),("EMEA","2","cell1")]
    assert execute(view,{**query,"selectors":selectors[:1]})["failure"]["code"] == "incomplete_list_coverage"
    mixed = [selectors[0],observation_selector(data["observations"][3],labels)]
    assert execute(data,{**query,"selectors":mixed})["failure"]["code"] == "incompatible_metric"

