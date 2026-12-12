from fibo_hybridqa.metric_scope_v6 import load_policy,select_rows


def test_metric_scope_excludes_archived_source_conflict_rows():
    rows=[{'question_id':'hybridqa:train:3328b65cda1b542f','value':1},
          {'question_id':'other','value':2}]
    selected,report=select_rows(rows,'source_conflict_controlled')
    assert [row['question_id'] for row in selected]==['other']
    assert report['input_count']==2 and report['included_count']==1


def test_metric_policy_defines_stable_scopes():
    value=load_policy()
    assert set(value['policies'])=={'raw_all','optimization_eligible',
        'source_conflict_controlled'}
