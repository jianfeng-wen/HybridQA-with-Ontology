"""Expose ReAct as an alternative runtime over the v10 construction path."""
from ..schema_workflow import digest
from ..semantic_linking import payload
from .passage_runtime import main
from .period_binding_runtime import PeriodBindingRuntime
from .react_agent import run_react

VERSION = "integrated-graph-react-candidate-v11"


class ReActRuntime(PeriodBindingRuntime):
    version = VERSION
    enable_threshold_recovery = False
    enable_components = False

    def answer_candidate(self, graph, source, question, client):
        refs = next((row["dimensions"] for row in self.fibo_index.values()
                     if row["context_id"] == graph["context_id"] and row["graph_sha256"] == digest(graph)), None)
        result = run_react(graph, payload(source), question, client, initial_limit=self.manifest["top_k"], references=refs,
                           enable_threshold_recovery=self.enable_threshold_recovery, enable_components=self.enable_components)
        return {**result, "release_id": self.release_id, "candidate_version": self.version}


if __name__ == "__main__":
    main(ReActRuntime)
