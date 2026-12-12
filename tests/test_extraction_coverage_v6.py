"""Deterministic extraction-coverage checks: gap location without a model call."""
from fibo_hybridqa.extraction_coverage_v6 import (audit, classify_issues, column_checks,
                                                 need_checks, relation_checks, table_view,
                                                 verdict)


def world():
    schema = {'classes': [{'id': 'Club', 'parents': []}, {'id': 'Stadium', 'parents': []},
                          {'id': 'LeagueSeason', 'parents': []}],
              'object_properties': [{'id': 'homeGround', 'domain': 'Club', 'range': 'Stadium',
                                     'label': 'home ground'},
                                    {'id': 'seasonCompetition', 'domain': 'LeagueSeason',
                                     'range': 'Club', 'label': 'competition'}],
              'data_properties': [{'id': 'stadiumName', 'domain': 'Stadium', 'datatype': 'string',
                                   'label': 'stadium name'},
                                  {'id': 'clubFoundedYear', 'domain': 'Club',
                                   'datatype': 'integer', 'label': 'founded year'}]}
    source = {'table': {'header_rows': [0],
                        'cells': [{'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
                                  {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Founded year'},
                                  {'id': 'c2', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'},
                                  {'id': 'c3', 'row': 1, 'column': 1, 'raw_text': '1900'}]}}
    return schema, source


def test_table_view_reads_headers_and_rows():
    schema, source = world()
    assert table_view(source) == {'headers': {0: 'Club', 1: 'Founded year'}, 'data_rows': 1}


def test_column_covered_when_a_matching_property_has_facts():
    schema, source = world()
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'}],
             'object_facts': [],
             'data_facts': [{'id': 'd1', 'subject': 'c_alpha', 'predicate': 'clubFoundedYear',
                             'value': '1900'}]}
    checks = column_checks(schema, source, graph)
    assert [check.status for check in checks] == ['covered']
    assert checks[0].facts['clubFoundedYear'] == 1


def test_column_flags_missing_property_and_undeclared_facts():
    schema, source = world()
    source['table']['cells'].append({'id': 'c9', 'row': 0, 'column': 2, 'raw_text': 'Nickname'})
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'}], 'object_facts': [],
             'data_facts': []}
    checks = column_checks(schema, source, graph)
    assert [check.status for check in checks] == ['property_without_facts', 'no_property']


def test_relation_checks_separate_dropped_edge_from_absent_range():
    schema, source = world()
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'},
                          {'id': 's_one', 'class_id': 'Stadium'}],
             'object_facts': [], 'data_facts': []}
    checks = {check.property_id: check for check in relation_checks(schema, graph)}
    # both endpoints exist, nothing emitted -> a dropped edge
    assert checks['homeGround'].status == 'dropped_edge'
    # no LeagueSeason entity -> inapplicable, not a build failure
    assert checks['seasonCompetition'].status == 'inapplicable'


def test_need_checks_flag_required_need_without_instances():
    schema, source = world()
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'}], 'object_facts': [],
             'data_facts': []}
    decision = {'checks': [{'requirement_id': 'n1', 'status': 'covered', 'required': True,
                            'schema_ids': ['homeGround']},
                           {'requirement_id': 'n2', 'status': 'review_required',
                            'required': True, 'schema_ids': ['clubFoundedYear']}]}
    gaps = need_checks(decision, schema, graph)
    assert [gap['requirement_id'] for gap in gaps] == ['n1']


def test_ledger_column_checks_trust_the_declared_ids():
    from fibo_hybridqa.extraction_coverage_v6 import ledger_column_checks
    schema = {'classes': [{'id': 'Club', 'parents': []}], 'object_properties': [],
              'data_properties': [{'id': 'clubFoundedYear', 'domain': 'Club',
                                   'datatype': 'integer', 'label': 'founded year'}]}
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Founded year'},
        {'id': 'c2', 'row': 0, 'column': 2, 'raw_text': 'Mascot'},
        {'id': 'c3', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'}]}}
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'}],
             'object_facts': [], 'data_facts': []}
    ledger = [
        {'column': 'Founded year', 'disposition': 'data_property',
         'element_ids': ['clubFoundedYear']},
        {'column': 'Mascot', 'disposition': 'not_modeled', 'reason': 'row label only'}]
    checks = {check.header: check for check in ledger_column_checks(ledger, schema, source, graph)}
    assert checks['Founded year'].status == 'property_without_facts'
    assert checks['Mascot'].status == 'not_modeled'
    assert checks['Club'].status == 'no_property'  # column missing from the ledger


def test_unrequested_dropped_edge_warns_instead_of_failing():
    from fibo_hybridqa.extraction_coverage_v6 import audit
    schema, source = world()
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'},
                          {'id': 's_one', 'class_id': 'Stadium'}],
             'object_facts': [], 'data_facts': [
                 {'id': 'd1', 'subject': 'c_alpha', 'predicate': 'clubFoundedYear', 'value': '1900'}]}
    record = audit(schema, source, graph)
    assert record['verdict'] == 'warn'
    # the same edge becomes blocking once a column or need asks for it
    ledger = [{'column': 'Home ground', 'disposition': 'object_property',
               'element_ids': ['homeGround']}]
    record = audit(schema, source, graph, ledger=ledger)
    assert record['verdict'] == 'fail'


def test_verdict_fails_on_provable_column_gap():
    schema, source = world()
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'},
                          {'id': 's_one', 'class_id': 'Stadium'}],
             'object_facts': [], 'data_facts': [], 'issues': []}
    record = audit(schema, source, graph)
    assert record['verdict'] == 'fail'
    assert any('no fact' in reason or 'no matching Schema property' in reason
               for reason in record['reasons'])


def test_self_reported_granularity_issue_warns():
    schema, source = world()
    graph = {'entities': [{'id': 'c_alpha', 'class_id': 'Club'}],
             'object_facts': [], 'data_facts': [
                 {'id': 'd1', 'subject': 'c_alpha', 'predicate': 'clubFoundedYear', 'value': '1900'}],
             'issues': ['only aggregate title rows are modeled for per-season facts']}
    record = audit(schema, source, graph)
    assert record['verdict'] == 'warn'
    assert record['issues']['by_kind'] == {'wrong_granularity': 1}


def test_classify_issues_buckets_the_kinds_seen_in_saved_graphs():
    kinds = classify_issues({'issues': [
        'Schema has no LeagueChampionship instances; only aggregate ClubLeagueTitle rows are modeled.',
        'Linked passages describe club attributes but Schema lacks compatible predicates; omitted.',
        'Schema has no property for the Liberian Cup competition.',
        'Section text lists eight teams; table lists eight rows, consistent.']})
    assert kinds['by_kind']['wrong_granularity'] == 1
    assert kinds['by_kind']['dropped_fact'] == 1
    assert kinds['by_kind']['missing_predicate'] == 1
    assert kinds['by_kind']['other'] == 1
    assert kinds['count'] == 4
