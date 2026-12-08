"""A single diagnostic repair layered on the v12 agent."""
from .component_groups import with_component_groups
from .passage_runtime import main
from .threshold_react_runtime import ThresholdReActRuntime


class ComponentReActRuntime(ThresholdReActRuntime):
    version = "integrated-component-react-candidate-v13"
    enable_components = True

    def answer_candidate(self, graph, source, question, client):
        return super().answer_candidate(with_component_groups(graph, source), source, question, client)


if __name__ == "__main__":
    main(ComponentReActRuntime)
