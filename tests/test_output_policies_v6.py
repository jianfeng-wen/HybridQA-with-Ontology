from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.output_policy_v6 import unit_unknown_policy
from fibo_hybridqa.surface_normalization_v6 import load_config,markers_for


def test_surface_markers_are_configurable_by_domain():
    assert 'fc' in markers_for('clubName','Club')
    assert 'stadium' in markers_for('stadiumName','Stadium')
    assert load_config()['version']=='surface-normalization-v1'


def test_unit_unknown_policy_is_blocking_and_auditable():
    policy=unit_unknown_policy()
    assert policy['severity']=='error' and policy['block_answer_ready'] is True
    assert policy['include_fact_id'] and policy['include_reported_value']


def test_output_adaptations_are_collected_in_semantic_audit():
    function={'id':'f','output_step':'names','steps':[
        {'id':'names','operator':'column_values','arguments':{'items':[],'field':'name'}}]}
    tests=[{'function_id':'f','status':'passed','arguments':{},
        'result':{'value':['A'],'output_adaptations':[{'code':'entity_label_fallback',
            'field':'name','entity_id':'e1','effective':'A','basis':'entity.label'}]}}]
    row=audit([function],tests)[0]
    assert row['output_audit'][0]['code']=='entity_label_fallback'
    assert row['output_audit_counts']=={'entity_label_fallback':1}
    assert row['findings'][0]['code']=='ENTITY_LABEL_FALLBACK'


def test_mixed_verified_and_unknown_filter_rows_keep_verified_candidates():
    from fibo_hybridqa.operator_contracts import call
    graph={'entities':[],'relations':[]}
    result=call('filter_numeric',{'entities':[
        {'id':'a','type':'Thing','properties':{'capacity':100},
         '_support_ids':['a'],'_unverified_properties':['capacity']},
        {'id':'b','type':'Thing','properties':{'capacity':100},
         '_support_ids':['b']}],
        'conditions':[{'field':'capacity','equals':100}]},graph)
    assert [row['id'] for row in result['entities']]==['b']
