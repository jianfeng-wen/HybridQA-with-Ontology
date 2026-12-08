import json

import pytest

from fibo_hybridqa import frozen_runtime


def test_release_stops_on_file_drift_before_loading_resources(monkeypatch,tmp_path):
    monkeypatch.setattr(frozen_runtime,"ROOT",tmp_path)
    resource = tmp_path/"schema.json"
    resource.write_text("{}",encoding="utf-8")
    env = {"OPENAI_MODEL":"test"}
    manifest = {"format_version":1,"model_configuration_sha256":frozen_runtime.model_signature(env),
                "files":{"schema.json":frozen_runtime.sha(resource)},"resources":{"schema":"schema.json"}}
    path = tmp_path/"release.json"
    path.write_text(json.dumps(manifest),encoding="utf-8")
    resource.write_text('{"changed": true}',encoding="utf-8")
    with pytest.raises(ValueError,match="Frozen release file changed"):
        frozen_runtime.Runtime(path,env)
    with pytest.raises(ValueError,match="Release model configuration mismatch"):
        frozen_runtime.Runtime(path,{"OPENAI_MODEL":"other"})

