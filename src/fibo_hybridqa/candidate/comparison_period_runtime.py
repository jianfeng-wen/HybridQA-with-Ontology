"""Expose source-verified reported comparison metadata in the candidate graph."""
from .amount_link_runtime import AmountLinkRuntime
from .comparison_periods import with_comparison_periods
from .passage_runtime import main

VERSION = "integrated-comparison-period-candidate-v8"


class ComparisonPeriodRuntime(AmountLinkRuntime):
    def build_views(self, record):
        original, graph, audit = super().build_views(record)
        updated, periods = with_comparison_periods(graph, record["source"])
        return original, updated, {**audit, "comparison_period_events": periods}

    def answer_candidate(self, graph, source, question, client):
        return {**super().answer_candidate(graph, source, question, client), "candidate_version": VERSION}


if __name__ == "__main__":
    main(ComparisonPeriodRuntime)

