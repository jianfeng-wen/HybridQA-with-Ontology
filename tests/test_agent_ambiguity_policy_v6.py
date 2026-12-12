import pytest

from fibo_hybridqa.operator_contracts import ContractError
from fibo_hybridqa.paper_function_agent_v6 import exclusive_multi_value_policy


def observations():
    return [{'value':[1989,1995,1990]}]


def test_exclusive_question_rejects_single_value_selected_from_multiple_observations():
    with pytest.raises(ContractError,match='do not select one'):
        exclusive_multi_value_policy(
            'What year was the only time the club won?',
            {'kind':'numeric','value':1990},observations())


def test_exclusive_question_allows_complete_observed_list():
    result=exclusive_multi_value_policy(
        'What year was the only time the club won?',
        {'kind':'list','value':['1989','1990','1995']},observations())
    assert result['status']=='all_values_surfaced'


def test_non_exclusive_question_keeps_normal_answer_behavior():
    result=exclusive_multi_value_policy(
        'Which year did the club win?',
        {'kind':'numeric','value':1990},observations())
    assert result['applied'] is False
