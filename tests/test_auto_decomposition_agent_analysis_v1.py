import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import analyze_auto_decomposition_agent_v1 as analysis


def row(sequence,equal=True):
    return {'sequence':sequence,'status':'completed','function_equivalent':True,
        'agent_answer_equal':equal,'baseline_agent':{'metrics':{'em':1,'f1':1},
            'answer_functions':['f']},
        'decomposed_agent':{'metrics':{'em':0,'f1':0.5},'answer_functions':['h','d']}}


def test_summary_supports_explicit_ambiguity_control():
    rows=[row(3,False),row(4,True)]
    all_metrics=analysis.summary(rows,set())
    controlled=analysis.summary(rows,{3})
    assert all_metrics['questions']==2 and all_metrics['baseline_em']==1
    assert controlled['questions']==1 and controlled['decomposed_em']==0
    assert controlled['decomposed_function_calls']==2
