import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_auto_decomposition_search_v1 as search


def test_equivalent_ignores_single_item_list_wrapping():
    assert search.equivalent(['A'],'A')
    assert not search.equivalent(['A','B'],'A')


def test_no_split_reason_distinguishes_missing_functions_tests_and_boundaries():
    base={'pipeline_function_count':1,'pipeline_functions_with_passed_tests':1,
        'runnable_baseline_test_count':1,'boundary_attempt_count':1,'rejection_counts':{
            'no_passed_tests':9,'value_mismatch':2,'catalog_admission_error':1}}
    assert search.no_split_reason({**base,'pipeline_function_count':0})=='no_pipeline_functions'
    assert search.no_split_reason({**base,'pipeline_functions_with_passed_tests':0})=='no_passed_pipeline_tests'
    assert search.no_split_reason({**base,'runnable_baseline_test_count':0})=='no_runnable_baseline'
    assert search.no_split_reason({**base,'boundary_attempt_count':0})=='no_entity_records_boundary'
    assert search.no_split_reason(base)=='value_mismatch'


def test_implementation_manifest_hashes_exist():
    hashes=search.implementation_hashes()
    assert 'scripts/run_auto_decomposition_search_v1.py' in hashes
    assert all(len(value)==64 for value in hashes.values())
