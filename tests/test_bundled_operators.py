"""No sibling project, top-level oak import, or credentials needed."""
import hashlib
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest


@pytest.mark.parametrize('name',['oak_runtime','oak_runtime_v4','oak_runtime_v6'])
def test_runtime_ignores_external_oak_and_uses_bundled_copy(monkeypatch,name):
    import importlib
    monkeypatch.setenv('OAK_PROJECT_ROOT',str(Path('not-an-existing-external-repository').resolve()))
    monkeypatch.setitem(sys.modules,'oak',ModuleType('oak'))
    monkeypatch.setitem(sys.modules,'oak.operators',ModuleType('oak.operators'))
    runtime=importlib.import_module('fibo_hybridqa.'+name)
    module=runtime.oak()
    bundled=Path(__file__).resolve().parents[1]/'src/fibo_hybridqa/_vendor/oak'
    assert Path(module.__file__).resolve()==(bundled/'operators.py').resolve()
    assert runtime.operator_manifest()['implementation']==str(bundled)
    assert module.lookup_entities({'entities':[{'id':'A','type':'Club','properties':{'name':'Club A'},'primary_key':{}}]},
        entity_types=['Club'])['entities'][0]['id']=='A'


def test_bundled_files_match_recorded_reproduction_snapshot():
    root=Path(__file__).resolve().parents[1]/'src/fibo_hybridqa/_vendor/oak'
    metadata=json.loads((root/'provenance.json').read_text(encoding='utf-8'))
    for name,digest in metadata['files'].items():
        assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest


def test_slot_extraction_is_local_and_does_not_call_network():
    from fibo_hybridqa._vendor.oak.slots import extract_runtime_slots
    class Backend:
        def ask(self,prompt,payload,stage):
            return {'slots':{'year':{'value':2019,'evidence':'2019','basis':'explicit'}}}
    result=extract_runtime_slots(query='Who won in 2019?',slot_specs={'year':{'type':'number','required':True}},backend=Backend())
    assert result['arguments']=={'year':2019}


def test_public_projection_preserves_appendix_b_identity_metadata():
    from fibo_hybridqa.operator_contracts import call

    entity = {'id': 'club1', 'type': 'Club', 'primary_key': {'code': 'A'},
              'properties': {'name': 'Club A'}, '_support_ids': ['fact1']}
    graph = {'entities': [entity], 'relations': []}
    selected = call('lookup_entities', {'primary_key': {'code': 'A'}}, graph)
    rows = call('project_properties', {'entities': selected, 'property_names': ['name']}, graph)
    assert rows[0]['id'] == 'club1'
    assert rows[0]['type'] == 'Club'
    assert rows[0]['primary_key'] == {'code': 'A'}
    assert rows[0]['_support_ids'] == ['fact1']
