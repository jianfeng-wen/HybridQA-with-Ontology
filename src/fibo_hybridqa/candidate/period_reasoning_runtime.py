"""Expose verified period reasoning in the integrated candidate runtime."""
from ..observation_retrieval import candidate_graph, rank
from .comparison_period_runtime import ComparisonPeriodRuntime
from .passage_runtime import main
from .period_reasoning import answer_period_question, period_intent

VERSION = "integrated-period-reasoning-candidate-v9"


class PeriodReasoningRuntime(ComparisonPeriodRuntime):
    def answer_candidate(self, graph, source, question, client):
        if not period_intent(question):
            return super().answer_candidate(graph, source, question, client)
        hits = rank(graph, question, limit=self.manifest["top_k"], include_evidence=True)
        result = answer_period_question(candidate_graph(graph, hits), graph, source, question, client)
        return {**result, "release_id": self.release_id, "candidate_version": VERSION, "candidates": hits}


if __name__ == "__main__":
    main(PeriodReasoningRuntime)
