"""Build a graph with verified direct revenue-amount links."""
from .amount_links import with_amount_links
from .passage_runtime import main
from .scope_runtime import ScopeRuntime

VERSION = "integrated-direct-amount-candidate-v7"


class AmountLinkRuntime(ScopeRuntime):
    def build_views(self, record):
        original, graph, audit = super().build_views(record)
        updated, links = with_amount_links(graph, record["source"])
        return original, updated, {**audit, "amount_link_events": links}

    def answer_candidate(self, graph, source, question, client):
        return {**super().answer_candidate(graph, source, question, client), "candidate_version": VERSION}


if __name__ == "__main__":
    main(AmountLinkRuntime)

