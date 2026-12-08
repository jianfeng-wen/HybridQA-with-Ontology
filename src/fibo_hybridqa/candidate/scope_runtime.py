"""Build a candidate view with evidence-bearing scopes and subset qualifiers."""
from .passage_runtime import main
from .row_runtime import RowRuntime
from .source_scopes import with_source_scopes

VERSION = "integrated-source-scope-candidate-v6"


class ScopeRuntime(RowRuntime):
    def build_views(self, record):
        original, graph, audit = super().build_views(record)
        result, scopes = with_source_scopes(graph, record["source"])
        return original, result, {**audit, "scope_events": scopes}

    def answer_candidate(self, graph, source, question, client):
        return {**super().answer_candidate(graph, source, question, client), "candidate_version": VERSION}


if __name__ == "__main__":
    main(ScopeRuntime)

