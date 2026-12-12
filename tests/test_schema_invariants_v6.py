"""Four domain-free Schema invariants: queryability, addressability, roles, constants."""
from fibo_hybridqa.schema_invariants_v6 import (cardinality, constant_columns, invariants,
                                               question_constants, roles, split_values)


def table():
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Capacity'},
        {'id': 'c2', 'row': 0, 'column': 2, 'raw_text': 'Winning years'},
        {'id': 'c3', 'row': 0, 'column': 3, 'raw_text': 'Runners-up'},
        {'id': 'c4', 'row': 0, 'column': 4, 'raw_text': 'Runners-up'},
        {'id': 'c5', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'},
        {'id': 'c6', 'row': 1, 'column': 1, 'raw_text': '54,208'},
        {'id': 'c7', 'row': 1, 'column': 2, 'raw_text': '1960, 1963, 1966'},
        {'id': 'c8', 'row': 1, 'column': 3, 'raw_text': '1980'},
        {'id': 'c9', 'row': 1, 'column': 4, 'raw_text': '1981'},
        {'id': 'c10', 'row': 2, 'column': 0, 'raw_text': 'Beta FC'},
        {'id': 'c11', 'row': 2, 'column': 1, 'raw_text': '15,000'},
        {'id': 'c12', 'row': 2, 'column': 2, 'raw_text': '1990, 1995'},
        {'id': 'c13', 'row': 2, 'column': 3, 'raw_text': '1999'},
        {'id': 'c14', 'row': 2, 'column': 4, 'raw_text': '2001'}]}}
    return source


def test_grouped_numbers_are_not_multi_values():
    assert split_values('54,208') == ['54,208']
    assert split_values('1960, 1963') == ['1960', '1963']
    assert split_values('Alt Park, Knowsley') == ['Alt Park', 'Knowsley']


def test_cardinality_flags_only_multi_value_columns():
    rows = {row.header: row for row in cardinality(table())}
    assert rows['Capacity'].cardinality == 'single'
    assert rows['Winning years'].cardinality == 'multi'
    assert rows['Winning years'].ratio == 1.0
    assert rows['Winning years'].example.startswith('1960')


def test_roles_detect_duplicate_headers():
    groups = roles(table())
    assert any(group['kind'] == 'duplicate_header' and group['header'] == 'Runners-up'
               for group in groups)
    assert [3, 4] in [group['columns'] for group in groups]


def test_constant_sources_separate_cells_passages_and_absent():
    from fibo_hybridqa.schema_invariants_v6 import constant_sources
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Founded year'},
        {'id': 'c2', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'},
        {'id': 'c3', 'row': 1, 'column': 1, 'raw_text': '1900'}],
        },
        'paragraphs': [{'id': 'p1', 'text': 'The 12th edition was played in April 2004.'}]}
    found = {item['value']: item for item in constant_sources(
        source, 'Which club from 1900 won the 12th edition in April 2004 and 1899 ?')}
    assert found['1900']['status'] == 'table_cell'
    assert found['12th']['status'] == 'linked_text'
    assert found['april']['status'] == 'linked_text'
    assert found['1899']['status'] == 'absent'


def test_question_constants_cover_years_ordinals_numbers_and_months():
    values = {item['value'] for item in question_constants(
        'Which club won the 58th season in 1960 and again in April 2004 with 42 % ?')}
    assert {'58th', '1960', '2004', '42 %', 'april'} <= values


def test_constant_columns_find_the_carrying_column():
    result = {item['value']: item for item in constant_columns(
        table(), 'Which club won in 1963 ?')}
    assert result['1963']['status'] == 'cell_match'
    assert result['1963']['columns'][0]['header'] == 'Winning years'
    assert result['1963']['only_inside_multi_value_cell'] is True


def test_invariants_report_addressability_and_role_violations():
    schema = {'classes': [{'id': 'Club', 'parents': []}], 'object_properties': [],
              'data_properties': [{'id': 'clubName', 'domain': 'Club', 'datatype': 'string'},
                                  {'id': 'clubCapacity', 'domain': 'Club', 'datatype': 'integer'},
                                  {'id': 'clubWinningYears', 'domain': 'Club', 'datatype': 'string'},
                                  {'id': 'clubRunnerUp', 'domain': 'Club', 'datatype': 'string'}]}
    ledger = [
        {'column': 'Club', 'disposition': 'identity', 'element_ids': ['clubName'], 'cardinality': 'single'},
        {'column': 'Capacity', 'disposition': 'data_property', 'element_ids': ['clubCapacity'],
         'cardinality': 'single'},
        {'column': 'Winning years', 'disposition': 'data_property', 'element_ids': ['clubWinningYears'],
         'cardinality': 'single'},
        {'column': 'Runners-up', 'disposition': 'data_property', 'element_ids': ['clubRunnerUp'],
         'cardinality': 'single'},
        {'column': 'Runners-up', 'disposition': 'data_property', 'element_ids': ['clubRunnerUp'],
         'cardinality': 'single'}]
    record = invariants(schema, table(), 'Which club won in 1963 ?', ledger)
    kinds = {violation['invariant'] for violation in record['violations']}
    assert record['status'] == 'fail'
    assert 'addressability' in kinds
    assert 'role_distinction' in kinds


def test_invariants_pass_when_the_ledger_is_honest():
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Founded year'},
        {'id': 'c2', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'},
        {'id': 'c3', 'row': 1, 'column': 1, 'raw_text': '1900'}]}}
    schema = {'classes': [{'id': 'Club', 'parents': []}], 'object_properties': [],
              'data_properties': [{'id': 'clubName', 'domain': 'Club', 'datatype': 'string'},
                                  {'id': 'clubFoundedYear', 'domain': 'Club', 'datatype': 'integer'}]}
    ledger = [
        {'column': 'Club', 'disposition': 'identity', 'element_ids': ['clubName'], 'cardinality': 'single'},
        {'column': 'Founded year', 'disposition': 'data_property', 'element_ids': ['clubFoundedYear'],
         'cardinality': 'single'}]
    record = invariants(schema, source, 'Which club was founded in 1900 ?', ledger)
    assert record['status'] == 'pass', record['violations']
