from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from round_history_audit_v1 import RoundAudit,changes
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.schema_policy_v6 import Schema


def make_round(root,n,previous=None):
    sc=Schema().model_dump();sc['classes']=[{'id':'Club','label':'Club','description':'v'+str(n),'parents':[],'primary_key':[]}]
    f=root/'questions'/f'{n:03d}'
    s.save(f/'schema_draft.json',sc);s.save(f/'schema_adopted.json',sc)
    s.save(f/'functions_adopted.json',[]);s.save(f/'initial/functions.json',[])
    s.save(f/'result.json',{'question_id':'q'+str(n),'initial':{'em':0},'final':{'em':1}})


def test_lineage_distinguishes_new_from_changed_prior_definition():
    before={'classes':[{'id':'Club','label':'Club'}],'functions':[]}
    after={'classes':[{'id':'Club','label':'Team'},{'id':'Ground'}],'functions':[{'id':'findClub'}]}
    rows=changes(before,after,{'classes:Club':{'first_round':1}},4)
    assert next(r for r in rows if r['id']=='Club')['affects_earlier_definition']
    assert not next(r for r in rows if r['id']=='Ground')['affects_earlier_definition']


def test_future_round_can_change_cumulative_definition_but_not_prior_snapshot(tmp_path):
    training=tmp_path/'train';audit=RoundAudit(training)
    make_round(training,1);audit.after(1)
    audit.before(2);make_round(training,2);audit.after(2)
    from experiment_data_hybridqa_v1 import read
    row=read(tmp_path/'round_audit/002.json')
    assert row['historical_files_unchanged']
    assert row['stages']['cumulative_adopted'][0]['first_introduced_round']==1
    # Reopening is stable; it must not erase audits or accept rewritten history.
    resumed=RoundAudit(training);resumed.before(1);resumed.after(1)
    p=training/'questions/001/schema_adopted.json';p.write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='Historical snapshot changed'):resumed.before(3)
