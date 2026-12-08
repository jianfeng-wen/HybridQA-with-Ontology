from fibo_hybridqa.judge import judge


def test_numeric_text_misrouting_is_verified_by_real_lookup():
    observation = {"id":"o","cell_id":"r1c1","source_id":"source","raw_value":"5",
                   "normalized_value":"5","normalization_factor":"1","evidence":[],"text_links":[],
                   "bindings":{"metric":["m"],"unit":["u"]}}
    graph = {"context_id":"c","observations":[observation],"dimensions":[
        {"id":"m","label":"Useful life"},
        {"id":"u","label":"years","unit_kind":"count"}
    ]}
    trace = {"case_id":"life","arm":"baseline","reference_cells":["r1c1"],
             "selected_cells":["r1c1"],"reference_kind":"numeric","reference_answer":"5",
             "answer_match":False,"plan":{"query":{"operation":"text"}},
             "candidates":[{"cell_id":"r1c1","observation_id":"o"}]}
    outcome = judge(trace,graph)
    assert [f["code"] for f in outcome["findings"]] == ["numeric_lookup_routed_to_text"]
    assert outcome["replays"][0]["execution"]["answer"]["value"] == "5"
    trace["reference_answer"] = "7"
    outcome = judge(trace,graph)
    assert outcome["replays"][0]["verified"] is False
    assert all(f["code"] != "numeric_lookup_routed_to_text" for f in outcome["findings"])


def test_judge_keeps_graph_coverage_distinct_from_retrieval():
    outcome = judge({"case_id":"x","arm":"fibo","reference_cells":["r1c1"],
                     "reference_kind":"numeric","candidates":[]},
                    {"context_id":"c","observations":[],"dimensions":[]})
    assert [f["stage"] for f in outcome["findings"]] == ["construction"]
    assert outcome["replays"] == []

