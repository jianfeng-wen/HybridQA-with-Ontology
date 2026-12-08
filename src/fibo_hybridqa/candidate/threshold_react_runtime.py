"""ReAct candidate with bounded evidence recovery and threshold counting."""
from .passage_runtime import main
from .react_runtime import ReActRuntime


class ThresholdReActRuntime(ReActRuntime):
    version = "integrated-threshold-react-candidate-v12"
    enable_threshold_recovery = True


if __name__ == "__main__":
    main(ThresholdReActRuntime)
