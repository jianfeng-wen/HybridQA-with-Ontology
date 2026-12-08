"""Bind shared annual periods before checking reported comparisons."""
from .amount_link_runtime import AmountLinkRuntime
from .annual_period_bindings import with_annual_period_bindings
from .comparison_periods import with_comparison_periods
from .passage_runtime import main
from .period_reasoning_runtime import PeriodReasoningRuntime

VERSION = "integrated-annual-period-binding-candidate-v10"


class PeriodBindingRuntime(PeriodReasoningRuntime):
    def build_views(self, record):
        original, graph, audit = AmountLinkRuntime.build_views(self, record)
        rebound, bindings = with_annual_period_bindings(graph, record["source"], record["interpretation"])
        final, comparisons = with_comparison_periods(rebound, record["source"])
        return original, final, {**audit, "annual_period_binding_events": bindings,
                                "comparison_period_events": comparisons}

    def answer_candidate(self, graph, source, question, client):
        return {**super().answer_candidate(graph, source, question, client), "candidate_version": VERSION}


if __name__ == "__main__":
    main(PeriodBindingRuntime)
