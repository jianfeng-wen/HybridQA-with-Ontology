import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_repair_decomposition_pilot_v1 as pilot


def test_repair_decomposition_module_has_no_gold_in_compose_inputs():
    source=Path(pilot.__file__).read_text(encoding='utf-8')
    build_payload=source[source.index("s.invoke(client,prompt"):source.index("s.FunctionPatch,validate")]
    assert "'gold'" not in build_payload
