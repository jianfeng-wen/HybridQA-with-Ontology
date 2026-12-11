from pathlib import Path
import sys

def test_chunked_pilot_rejects_nonempty_output(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_chunked_build_pilot_v7 as pilot

    (tmp_path / "existing.txt").write_text("keep", encoding="utf-8")
    try:
        pilot.run(tmp_path, tmp_path / "train", [7])
    except ValueError as exc:
        assert "not empty" in str(exc)
    else:
        raise AssertionError("Expected a refusal to overwrite a diagnostic output")
