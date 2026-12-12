from fibo_hybridqa.paper_function_agent_v6 import Action


def test_action_schema_supports_prior_result_binding():
    action=Action.model_validate({'action':'call_function','function_id':'downstream',
        'arguments':{'input_records':{'$result':'result1'}}})
    assert action.arguments['input_records']['$result']=='result1'
