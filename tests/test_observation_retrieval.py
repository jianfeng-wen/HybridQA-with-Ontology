from fibo_hybridqa.observation_retrieval import candidate_graph, rank


def test_reviewed_reference_boosts_only_for_matching_terms():
    graph = {"dimensions":[{"id":"d0","label":"Unmapped"},{"id":"d1","label":"Software"}],
             "observations":[{"id":"o0","cell_id":"r0","bindings":{"category":["d0"]}},
                             {"id":"o1","cell_id":"r1","bindings":{"category":["d1"]}}]}
    refs = {"d1":[{"iri":"urn:asset","purpose":"broader_category","labels":["intangible asset"],
                  "definitions":["identifiable non-monetary asset that lacks physical substance"]}]}
    assert rank(graph,"physical substance",limit=1)[0]["observation_id"] == "o0"
    assert rank(graph,"physical substance",refs,1)[0]["observation_id"] == "o1"
    assert rank(graph,"physical substance",refs,1)[0]["reference_matches"][0]["iri"] == "urn:asset"


def test_pruning_drops_incomplete_relations():
    graph = {"observations":[{"id":"whole"},{"id":"a"},{"id":"b"}],
             "partitions":[{"whole":"whole","members":["a","b"]}],
             "decompositions":[{"whole":"whole","component":"a"}]}
    result = candidate_graph(graph,[{"observation_id":"whole"},{"observation_id":"a"}])
    assert [row["id"] for row in result["observations"]] == ["whole","a"]
    assert result["partitions"] == []
    assert result["decompositions"] == graph["decompositions"]


def test_text_baseline_uses_direct_links_without_double_counting_reference_words():
    graph = {"dimensions":[{"id":"d","label":"Prepared chicken"}],
             "observations":[{"id":"o","cell_id":"r0","bindings":{"category":["d"]},"text_links":[
                 {"applicability":"direct","evidence":{"quote":"finished goods"}},
                 {"applicability":"subset","evidence":{"quote":"restricted subgroup"}}
             ]}]}
    refs = {"d":[{"iri":"urn:product","purpose":"broader_category","labels":["product"],
                  "definitions":["finished goods"]}]}
    hit, = rank(graph,"finished goods restricted subgroup",refs,include_evidence=True)
    assert hit["evidence_matches"] == ["finished","good"]
    assert hit["evidence_score"] > 0
    assert hit["fibo_boost"] == 0

