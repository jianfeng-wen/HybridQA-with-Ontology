import importlib
from pathlib import Path
import json


def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    return importlib.import_module('run_frozen_sequential_15')


def test_only_exact_final_function_versions_passed_in_training_are_frozen(tmp_path,monkeypatch):
    m=runner(monkeypatch);monkeypatch.setattr(m,'ROOT',tmp_path)
    folder=tmp_path/'train/questions/001/initial';folder.mkdir(parents=True)
    original={'id':'f','implementation':'old'}
    (folder/'functions.json').write_text(json.dumps([original]))
    (folder/'function_tests.json').write_text(json.dumps({'tests':[{'status':'passed','function_id':'f'}]}))
    eligible,_=m.eligible_functions(tmp_path/'train',[original])
    assert eligible==[original]
    eligible,details=m.eligible_functions(tmp_path/'train',[{'id':'f','implementation':'new'}])
    assert eligible==[] and details[0]['eligible'] is False


def test_billing_block_does_not_become_zero_accuracy(tmp_path,monkeypatch):
    m=runner(monkeypatch)
    result=m.summarize(tmp_path,{'frozen_function_count':50},blocked={'http_status':402})
    assert result['completed_questions']==0
    assert result['em'] is None and result['f1'] is None
    assert result['test_time_kernel_changes'] is False
