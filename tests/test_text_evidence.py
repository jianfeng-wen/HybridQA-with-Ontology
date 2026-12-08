import json

from fibo_hybridqa.text_evidence import linked_candidates, select_span


class Client:
    def __init__(self, span):
        self.span = span

    def complete(self, prompt, packet):
        assert [c["candidate_id"] for c in packet["candidates"]] == ["c1"]
        return json.dumps({"status":"answered","candidate_id":"c1","span":self.span}),None,"stop"


def test_span_must_be_in_direct_link_and_offsets_are_source_relative():
    paragraph = "Previous sentence. (a) Sales include shop revenue."
    row = {"evidence":[{"source_id":"sample:paragraph:a","quote":paragraph},
                       {"source_id":"sample:paragraph:b","quote":"Other years include cash."}],
           "text_links":[{"relation":"footnote","applicability":"direct",
                          "evidence":{"source":"p0","quote":"(a) Sales include shop revenue."}},
                         {"relation":"scope","applicability":"subset",
                          "evidence":{"source":"p1","quote":"Other years include cash."}}]}
    step, failure, value = select_span("What does sales include?",row,Client("shop revenue."))
    selected = step["text_selection"]["selected"]
    assert failure is None
    assert selected["source_id"] == "sample:paragraph:a"
    assert paragraph[selected["start"]:selected["end"]] == value == "shop revenue."
    assert select_span("What does sales include?",row,Client("cash."))[1] == "span_not_unique_in_link"


def test_link_with_ambiguous_source_is_excluded():
    row = {"evidence":[{"source_id":f"sample:paragraph:{i}","quote":"same text"} for i in range(2)],
           "text_links":[{"relation":"footnote","applicability":"direct",
                          "evidence":{"source":"p0","quote":"same text"}}]}
    assert linked_candidates(row) == []

