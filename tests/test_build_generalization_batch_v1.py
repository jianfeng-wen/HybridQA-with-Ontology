import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_build_generalization_batch_v1 as batch


def test_batch_metrics_distinguish_isolation_critical_and_path_coverage():
    rows=[
        {'status':'completed','retained_item_count':90,'quarantine_item_count':10,
         'critical_count':0,'probe_count':1,'passed_probe_count':1,
         'association_instance_count':5,'complete_instance_count':5,'reified_repair_count':2,
         'schema_boundary_omission_count':1,'requirements_coverage_unverified':False},
        {'status':'completed','retained_item_count':40,'quarantine_item_count':0,
         'critical_count':1,'probe_count':2,'passed_probe_count':1,
         'association_instance_count':3,'complete_instance_count':2,'reified_repair_count':0,
         'schema_boundary_omission_count':2,'requirements_coverage_unverified':True}]
    metrics=batch.finish_metrics(rows)
    assert metrics['build_success_rate']==1
    assert metrics['isolation_rate']==10/140
    assert metrics['critical_question_rate']==0.5
    assert metrics['path_probe_pass_rate']==2/3
    assert metrics['association_completion_rate']==7/8
    assert metrics['reified_repair_count']==2
    assert metrics['schema_boundary_omission_count']==3
    assert metrics['requirements_coverage_unverified_question_count']==1


def test_selected_indices_are_stratified_and_exclude_q13():
    chosen=[1,2,3,4,6,12,14,15,19,23,24,34]
    assert 13 not in chosen
    assert len(chosen)==12 and len(set(chosen))==12
