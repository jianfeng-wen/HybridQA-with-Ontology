import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_p0_regression_gate_v1 as gate


def test_p0_contract_validates_archive_and_policy():
    contract=gate.read(Path(__file__).resolve().parents[1]/
        'configs/p0_v3_regression_baseline_v1.json')
    result=gate.validate_contract(contract)
    assert result['status']=='passed'
    assert result['snapshot_id']=='BS_91291da643489661d6af7af0e1774926'


def test_float_compare_tolerates_serialization_only():
    assert gate.close(0.1+0.2,0.3)
    assert not gate.close(0.4,0.5)
