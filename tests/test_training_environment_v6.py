from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_hybridqa_function_v6 as driver


def test_safe_training_environment_allows_only_declared_runtime_controls():
    value = driver.safe_training_environment(
        {
            "BUILD_MODE": "chunked",
            "FUNCTION_REGISTRY_MODE": "current_graph",
            "ENTITY_PAIRWISE_MODE": "off",
        }
    )
    assert value == {
        "BUILD_MODE": "chunked",
        "FUNCTION_REGISTRY_MODE": "current_graph",
        "ENTITY_PAIRWISE_MODE": "off",
    }
    with pytest.raises(ValueError, match="Unsupported training environment"):
        driver.safe_training_environment({"OPENAI_API_KEY": "secret"})
