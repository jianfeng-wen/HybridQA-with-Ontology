from copy import deepcopy
from pathlib import Path
import sys

import pytest

from fibo_hybridqa.auto_decomposition_catalog_v6 import decompose_admitted
from fibo_hybridqa.domain_graph_v6 import coverage_record, validate_shapes
from fibo_hybridqa.domain_kernel_v6 import domain_sample, guard_schema, transition
from fibo_hybridqa.domain_probes_v6 import fixtures
from fibo_hybridqa.function_catalog_policy_v6 import select_catalog
from fibo_hybridqa.paper_function_agent_v6 import record_bindings
from fibo_hybridqa.sequential_schema_v4 import digest
from test_auto_decomposition_catalog_v6 import fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import run_hybridqa_function_v6 as driver


def test_full_rows_and_repeated_headers():
    cells = [dict(row=i, column=j, id=f'{i}.{j}', raw_text='Name' if not i else str(i+j),
                  links=[] if not j else ['a', 'b']) for i in range(10) for j in range(2)]
    source = dict(context_id='a', paragraphs=[],
                  table=dict(title='x', url='y', cells=cells, header_rows=[0]))
    sample = domain_sample(source)
    assert sample['sampling']['selected_rows'] == list(range(1, 10))
    assert sample['column_profiles'][1]['multiple_links'] == 9
    assert sample['column_profiles'][0]['linked'] == 0
    graph = dict(entities=[], data_facts=[], object_facts=[])
    schema = dict(object_properties=[dict(id='link')], data_properties=[])
    audit = coverage_record(schema, source, graph, [dict(requirement_id='need', schema_ids=['link'])])
    assert len(audit['columns']) == 2
    assert audit['predicate_gaps'][0]['absent_predicates'] == ['link']
    assert 'need' not in str(audit['focus']['source_recheck'])


def test_protect_signatures_but_permit_extensions():
    schema = {'classes': [{'id':'Club', 'primary_key':[['name']]}]}
    extended = deepcopy(schema)
    extended['classes'].append({'id':'Team'})
    assert guard_schema(schema, extended) == extended
    extended['classes'][0]['primary_key'] = [['city']]
    with pytest.raises(ValueError, match='signature'):
        guard_schema(schema, extended)
    with pytest.raises(ValueError, match='removed'):
        guard_schema(schema, {})


def test_same_subject_two_different_column_roles():
    from fibo_hybridqa.domain_graph_v6 import column_candidates, role_conflicts
    source = {'table': {'header_rows':[0], 'cells':[
        dict(id='h1', row=0, column=1, raw_text='Kit manufacturer'),
        dict(id='h2', row=0, column=2, raw_text='Shirt  sponsor'),
        dict(id='a', row=1, column=1, raw_text='A'), dict(id='b', row=1, column=2, raw_text='B')]}}
    schema = {'object_properties':[dict(id='sponsor', label='shirt Sponsor')]}
    hints = column_candidates(schema, source)
    assert hints == [dict(column=2, header_id='h2', predicate_candidates=['sponsor'])]
    graph = dict(data_facts=[], object_facts=[
        dict(subject='club', predicate='sponsor', evidence=[dict(source_id=x)]) for x in ('a','b')])
    issue, = role_conflicts(source, graph, hints)
    assert issue['other_cells']==['a'] and issue['matching_cells']==['b']
    graph['object_facts'][0]['subject']='different_club'
    assert not role_conflicts(source, graph, hints)


@pytest.mark.parametrize('kind', ['min_cardinality', 'exact_cardinality', 'some_values_from'])
def test_shapes_check_each_instance(kind):
    constraint = dict(id='one', class_id='Club', property_id='home', count=1,
                      kind=kind, filler_class='City')
    graph = dict(entities=[dict(id='a', class_id='Club'), dict(id='b', class_id='Club'),
                           dict(id='c', class_id='City')],
                 data_facts=[], object_facts=[dict(subject='a', predicate='home', object='c')])
    record = validate_shapes(dict(constraints=[constraint]), graph)
    assert not record['conforms'] and [v['entity'] for v in record['violations']] == ['b']
    graph['object_facts'].append(dict(subject='b', predicate='home', object='c'))
    assert validate_shapes(dict(constraints=[constraint]), graph)['conforms']


def test_disjoint_class_and_value_range_shapes():
    graph = dict(entities=[dict(id='a', class_id='Club'), dict(id='b', class_id='Person')],
                 class_assertions=[dict(entity_id='a', class_id='Person')],
                 data_facts=[], object_facts=[dict(subject='a', predicate='home', object='b')])
    constraints = [dict(id='X', kind='disjoint_classes', class_id='Club', other_class='Person'),
                   dict(id='Y', kind='all_values_from', class_id='Club', property_id='home', filler_class='City')]
    assert [v['constraint'] for v in validate_shapes(dict(constraints=constraints), graph)['violations']] == ['X','Y']


def test_rollback_does_not_depend_on_em():
    old = dict(id='f')
    new = dict(id='g')
    receipt = dict(function_id='g', definition_sha256=digest(new), status='passed',
                   result=dict(value=0, fact_ids=['d']))
    candidate = dict(schema={}, graph={'entities':[{}], 'graph_quality':{'passed':True}},
                     functions=[old, new], tests=[receipt], metrics={'em':0})
    assert transition({}, [old], candidate, [], True)['schema_status']=='adopted'
    candidate['metrics']['em']=1
    assert transition({}, [old], candidate, ['error'], True)['schema_status']=='rejected'
    assert transition({}, [old], candidate, [], False)['function_status']=='pending'
    receipt['result']['value']=[]
    assert 'execution_receipt' in transition({}, [old], candidate, [], True)['blockers']
    candidate['functions']=[new]
    assert 'function_removal' in transition({}, [old], candidate, [], True)['blockers']
    candidate['graph']['graph_quality']['passed']=False
    assert 'graph_quality' in transition({}, [old], candidate, [], True)['blockers']


def test_negative_fixture_cannot_replace_prior_tool():
    old = {'id':'f', 'label':'old'}
    new = {'id':'f', 'label':'new'}
    proposal = dict(upsert=[new], remove_ids=[])
    record = dict(function_id='f', status='passed', definition_sha256=digest(new),
                  result={'value':[], 'fact_ids':['x']})
    catalog, report = select_catalog([old], proposal, [new], [record])
    assert catalog == [old] and report['pending_upsert_ids'] == ['f']


def test_old_probe_requires_observable_support(monkeypatch):
    probe = dict(question_id='q', function_id='f', arguments={}, value=['historical'], graph={})
    assert driver.replay_probes({}, [], [probe])
    monkeypatch.setattr(driver, 'enrich', lambda schema, graph: graph)
    for value, failed in [([], True), (['corrected'], False), (0, False)]:
        monkeypatch.setattr(driver, 'run_function', lambda *a, **kw: dict(value=value, fact_ids=['x']))
        assert bool(driver.replay_probes({}, [{'id':'f'}], [probe])) == failed


def test_keep_parent_and_suggest_typed_reuse():
    schema, graph, function, record = fixture()
    library, tests, report = decompose_admitted([function], [record], schema, graph,
        {'cell':'P1 S1 C1'}, None, 'Find club for P1', None, keep_original=True)
    assert len(library) == 3 and function in library and record in tests
    helper = next(f for f in library if f['output_kind']=='records')
    result = next(t['result'] for t in tests if t['function_id']==helper['id'])
    suggestions = record_bindings(schema, library, {'result1':result})
    assert suggestions == [{'function_id':report['records'][0]['downstream_id'],
                            'arguments':{'input_records':{'$result':'result1'}}}]
    assert not record_bindings(schema, library, {'result1': {**result, 'fact_ids':[]}})
    assert fixtures(function, schema, graph) == [{'player_name':'P1'}]


def test_stage_receipts_are_not_lost_after_function_only_repair():
    fn = {'id': 'select', 'label': 'old'}
    initial = dict(functions=[fn], graph={'id':'original'}, tests=[
        dict(function_id='select', arguments={'a':1}, result={'value':0}, status='passed',
             definition_sha256=digest(fn))])
    repaired = dict(functions=[fn], graph={'id':'repair'}, tests=[])
    probes = driver.stage_probes('q', initial) + driver.stage_probes('q', repaired)
    assert driver.committed_probes(probes + probes, [fn]) == probes
    assert probes[0]['graph'] == initial['graph'] and 'gold' not in probes[0]
    assert not driver.committed_probes(probes, [dict(id='select', label='new')])


def test_evidence_witness_needs_same_element_address_and_quote():
    from fibo_hybridqa.domain_graph_v6 import evidence_witnesses
    ref = {'source_id':'p', 'quote':'home of'}
    needs = {'needs':[dict(id='n', required=True, evidence=[ref])]}
    mappings = [dict(requirement_id='n', status='covered', schema_ids=['home'])]
    fact = dict(id='f', predicate='home', evidence=[dict(source_id='p', quote='home of Club A')])
    graph = dict(entities=[], data_facts=[], object_facts=[fact])
    assert evidence_witnesses(needs, mappings, graph)[0]['matched'] == ['f']
    fact['evidence'][0]['source_id']='other'
    assert evidence_witnesses(needs, mappings, graph)[0]['status'] == 'check_evidence'


def test_release_metadata_requires_a_matching_committed_kernel(tmp_path):
    last = {'sequence': 1, 'adopted_schema_sha256': digest({}), 'adopted_functions_sha256': digest([])}
    status = dict(status='completed', results=[last], freeze_ready=True)
    with pytest.raises(ValueError, match='commit receipt'):
        driver.release_metadata(tmp_path, status, {}, [])
    driver.s.save(tmp_path/'questions/001/result.json', last)
    assert driver.release_metadata(tmp_path, status, {}, [])['release_status'] == 'ready'
    with pytest.raises(ValueError, match='last committed'):
        driver.release_metadata(tmp_path, status, {}, [{'id':'modified'}])
    status['freeze_ready'] = False
    assert driver.release_metadata(tmp_path, status, {}, [])['release_status'] == 'diagnostic_only'
    driver.s.save(tmp_path/'manifest.json', {})
    status['results'] = []
    assert driver.release_metadata(tmp_path, status, {}, [])['release_status'] == 'unverified'
    driver.s.save(tmp_path/'manifest.json', {'function_admission':'joint_contract_v1'})
    with pytest.raises(ValueError, match='Missing joint'):
        driver.release_metadata(tmp_path, status, {}, [])
