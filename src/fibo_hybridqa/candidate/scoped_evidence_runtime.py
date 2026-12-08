"""Expose the new evidence path and preserve the frozen graph path on unrelated questions."""
from .component_react_runtime import ComponentReActRuntime
from .passage_runtime import main
from .scoped_evidence_react import evidence_mode, run_scoped_evidence


class ScopedEvidenceRuntime(ComponentReActRuntime):
    version = "integrated-scoped-evidence-candidate-v14"

    def answer_candidate(self, graph, source, question, client):
        if evidence_mode(question) is None:
            return super().answer_candidate(graph, source, question, client)
        run = run_scoped_evidence(graph, source, question, client)
        return {**run, "release_id": self.release_id, "candidate_version": self.version}


if __name__ == "__main__":
    main(ScopedEvidenceRuntime)
