import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_hardened_build_agent_batch_v1 as batch


def test_hardened_agent_metrics_compare_official_scores_only():
    rows=[{'status':'completed','metrics':{'em':1,'f1':0.8},'baseline_metrics':{'em':0,'f1':0.4}},
          {'status':'completed','metrics':{'em':0,'f1':0.2},'baseline_metrics':{'em':0,'f1':0.4}}]
    value=batch.metrics(rows)
    assert value['em']==0.5 and value['baseline_em']==0
    assert value['f1']==0.5 and value['baseline_f1']==0.4
    assert value['em_delta']==0.5 and value['f1_delta']==0.1
