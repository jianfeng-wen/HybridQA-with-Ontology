import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_auto_decomposition_agent_v1 as pilot


def test_completed_cases_are_loaded_dynamically_and_can_be_filtered(tmp_path):
    path=tmp_path/'results.json'
    path.write_text('{"results":[{"sequence":3,"status":"completed","selected":{'
        '"function_id":"f","boundary":"b","helper":{"id":"h"},'
        '"downstream":{"id":"d"},"probe":{"x":1},'
        '"baseline_value":[1],"decomposed_value":[1]}},'
        '{"sequence":4,"status":"no_valid_split"}]} ',encoding='utf-8')
    rows=pilot.completed_cases(path)
    assert len(rows)==1 and rows[0]['sequence']==3
    assert pilot.completed_cases(path,[4])==[]


def test_equivalence_normalizes_single_item_lists():
    assert pilot.equivalent(['A'],'A')
    assert pilot.answer_equivalent({'value':['A']},{'value':'A'})
    assert not pilot.equivalent(['A','B'],'A')
