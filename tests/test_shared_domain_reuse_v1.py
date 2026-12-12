import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_shared_domain_reuse_v1 as experiment


def function(property_name):
    return {'parameters':[{'name':'club_name','kind':'string','class_id':None,
            'property_id':None,'required':True,'nullable':False,'slot':{'type':'string'},
            'resolver':None,'description':'ignored'}],
        'steps':[{'id':'clubs','operator':'lookup_entities','arguments':{'entity_types':['Club'],
            'property_filters':{'clubName':{'$param':'club_name'}}},
            'expression':None}],
        'output_kind':'records','answer_ready':False,'semantic_task':'lookup'}


def test_function_signature_ignores_descriptions_but_tracks_semantics():
    left=function('a');right=function('b')
    right['parameters'][0]['name']='club_alias'
    right['steps'][0]['arguments']['property_filters']['clubName']={'$param':'club_alias'}
    assert experiment.function_signature(left)==experiment.function_signature(right)
    right['steps'][0]['arguments']['entity_types']=['Player']
    assert experiment.function_signature(left)!=experiment.function_signature(right)
