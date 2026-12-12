"""Column-ledger patch contract: every table column must be dispositioned."""
import pytest

from fibo_hybridqa.column_ledger_patch_v6 import (cross_check, header_columns,
                                                 ledger_feedback, validate_ledger)


def world():
    schema = {'classes': [{'id': 'Club', 'parents': [], 'primary_key': [['clubName']]},
                          {'id': 'Stadium', 'parents': []}],
              'object_properties': [{'id': 'homeGround', 'domain': 'Club', 'range': 'Stadium',
                                     'label': 'home ground'}],
              'data_properties': [{'id': 'clubName', 'domain': 'Club', 'datatype': 'string',
                                   'label': 'club name'},
                                  {'id': 'clubFoundedYear', 'domain': 'Club',
                                   'datatype': 'integer', 'label': 'founded year'}]}
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Founded year'},
        {'id': 'c2', 'row': 0, 'column': 2, 'raw_text': 'Home ground'},
        {'id': 'c3', 'row': 0, 'column': 3, 'raw_text': 'Notes'},
        {'id': 'c4', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'}]}}
    return schema, source


def test_header_columns_skips_the_row_label():
    _schema, source = world()
    assert header_columns(source) == [(0, 'Club'), (1, 'Founded year'), (2, 'Home ground'), (3, 'Notes')]


def test_complete_ledger_passes():
    schema, source = world()
    ledger = [
        {'column': 'Club', 'disposition': 'identity', 'element_ids': ['clubName'],
         'reason': ''},
        {'column': 'Founded year', 'disposition': 'data_property',
         'element_ids': ['clubFoundedYear'], 'reason': ''},
        {'column': 'Home ground', 'disposition': 'object_property',
         'element_ids': ['homeGround'], 'reason': ''},
        {'column': 'Notes', 'disposition': 'not_modeled', 'element_ids': [],
         'reason': 'free-text footnote without business meaning'}]
    report = validate_ledger(ledger, schema, source)
    assert report['ok'], report['errors']
    assert report['counts']['not_modeled'] == 1


def test_missing_column_is_an_error_that_names_the_header():
    schema, source = world()
    ledger = [{'column': 'Founded year', 'disposition': 'data_property',
               'element_ids': ['clubFoundedYear'], 'reason': ''}]
    report = validate_ledger(ledger, schema, source)
    assert not report['ok']
    assert any("'Home ground' has no ledger entry" in error for error in report['errors'])
    assert 'Home ground' in ledger_feedback(report)


def test_disposition_must_match_the_element_kind():
    schema, source = world()
    ledger = [
        {'column': 'Founded year', 'disposition': 'object_property',
         'element_ids': ['clubFoundedYear'], 'reason': ''},
        {'column': 'Home ground', 'disposition': 'data_property',
         'element_ids': ['homeGround'], 'reason': ''},
        {'column': 'Notes', 'disposition': 'not_modeled', 'element_ids': [], 'reason': 'footnote'}]
    report = validate_ledger(ledger, schema, source)
    assert not report['ok']
    assert any('is not an object property' in error for error in report['errors'])
    assert any('is not a data property' in error for error in report['errors'])


def test_not_modeled_needs_a_reason_and_no_ids():
    schema, source = world()
    ledger = [
        {'column': 'Founded year', 'disposition': 'data_property',
         'element_ids': ['clubFoundedYear'], 'reason': ''},
        {'column': 'Home ground', 'disposition': 'object_property',
         'element_ids': ['homeGround'], 'reason': ''},
        {'column': 'Notes', 'disposition': 'not_modeled', 'element_ids': ['clubName'],
         'reason': '   '}]
    report = validate_ledger(ledger, schema, source)
    assert any('needs a reason' in error for error in report['errors'])
    assert any('must not cite element ids' in error for error in report['errors'])


def test_duplicate_and_unknown_columns_are_rejected():
    schema, source = world()
    ledger = [
        {'column': 'Founded year', 'disposition': 'data_property',
         'element_ids': ['clubFoundedYear'], 'reason': ''},
        {'column': 'Founded year', 'disposition': 'not_modeled', 'element_ids': [], 'reason': 'x'},
        {'column': 'Home ground', 'disposition': 'object_property',
         'element_ids': ['homeGround'], 'reason': ''},
        {'column': 'Mascot', 'disposition': 'not_modeled', 'element_ids': [], 'reason': 'x'}]
    report = validate_ledger(ledger, schema, source)
    assert any('more often than it appears' in error for error in report['errors'])
    assert any('not in the table' in error for error in report['errors'])
    assert any("'Club' has no ledger entry" in error for error in report['errors'])


def test_multi_value_column_must_be_declared_multi_and_addressable():
    schema = {'classes': [{'id': 'Club', 'parents': [], 'primary_key': [['clubName']]}],
              'object_properties': [],
              'data_properties': [{'id': 'clubName', 'domain': 'Club', 'datatype': 'string'},
                                  {'id': 'clubWinningYears', 'domain': 'Club',
                                   'datatype': 'string'}]}
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Winning years'},
        {'id': 'c2', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'},
        {'id': 'c3', 'row': 1, 'column': 1, 'raw_text': '1960, 1963'}]}}
    ledger = [
        {'column': 'Club', 'disposition': 'identity', 'element_ids': ['clubName'],
         'cardinality': 'single'},
        {'column': 'Winning years', 'disposition': 'data_property',
         'element_ids': ['clubWinningYears'], 'cardinality': 'single'}]
    report = validate_ledger(ledger, schema, source)
    assert any('cardinality must be multi' in error for error in report['errors'])
    ledger[1]['cardinality'] = 'multi'
    report = validate_ledger(ledger, schema, source)
    assert any('needs an addressable description' in error for error in report['errors'])
    ledger[1]['addressable'] = 'one fact per year keyed by the club'
    assert validate_ledger(ledger, schema, source)['ok']


def test_repeated_header_needs_distinct_roles():
    schema, source = world()
    source['table']['cells'].append({'id': 'c7', 'row': 0, 'column': 4, 'raw_text': 'Home ground'})
    base = [
        {'column': 'Club', 'disposition': 'identity', 'element_ids': ['clubName']},
        {'column': 'Founded year', 'disposition': 'data_property', 'element_ids': ['clubFoundedYear']},
        {'column': 'Notes', 'disposition': 'not_modeled', 'element_ids': [], 'reason': 'x'}]
    without_roles = base + [
        {'column': 'Home ground', 'disposition': 'object_property', 'element_ids': ['homeGround']},
        {'column': 'Home ground', 'disposition': 'object_property', 'element_ids': ['homeGround']}]
    report = validate_ledger(without_roles, schema, source)
    assert any('role_distinction' in error for error in report['errors'])
    with_roles = base + [
        {'column': 'Home ground', 'disposition': 'object_property', 'element_ids': ['homeGround'],
         'role': 'current'},
        {'column': 'Home ground', 'disposition': 'object_property', 'element_ids': ['homeGround'],
         'role': 'historical'}]
    assert validate_ledger(with_roles, schema, source)['ok']


def test_constant_ledger_must_match_where_the_constant_occurs():
    from fibo_hybridqa.column_ledger_patch_v6 import validate_constants
    schema = {'classes': [{'id': 'Club', 'parents': [], 'primary_key': [['clubName']]},
                          {'id': 'Edition', 'parents': []}],
              'object_properties': [],
              'data_properties': [{'id': 'clubName', 'domain': 'Club', 'datatype': 'string'},
                                  {'id': 'editionLabel', 'domain': 'Edition',
                                   'datatype': 'string'}]}
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'}]},
        'paragraphs': [{'id': 'p1', 'text': 'They won the 12th edition.'}]}
    question = 'Which club won the 12th edition and what happened in 1899 ?'
    good = [{'constant': '12th', 'source': 'linked_text', 'element_ids': ['editionLabel']},
            {'constant': '1899', 'source': 'unavailable', 'reason': 'not in the corpus'}]
    report = validate_constants(good, schema, source, question)
    assert report['ok'], report['errors']
    assert report['unavailable'] == ['1899']
    wrong = [{'constant': '12th', 'source': 'table_column', 'element_ids': ['editionLabel']},
             {'constant': '1899', 'source': 'linked_text', 'element_ids': ['editionLabel']}]
    report = validate_constants(wrong, schema, source, question)
    assert not report['ok']
    assert any('only occurs in the linked text' in error for error in report['errors'])
    assert any('does not occur in the table or linked text' in error for error in report['errors'])


def test_cross_check_flags_a_claim_the_schema_cannot_support():
    schema, source = world()
    ledger = [{'column': 'Founded year', 'disposition': 'data_property',
               'element_ids': ['clubFoundedYear'], 'reason': ''},
              {'column': 'Home ground', 'disposition': 'object_property',
               'element_ids': ['homeGround'], 'reason': ''},
              {'column': 'Notes', 'disposition': 'data_property',
               'element_ids': ['clubFoundingYear'], 'reason': ''}]
    result = cross_check(ledger, schema, source)
    assert not result['agree']
    assert any(item['column'] == 'Notes' for item in result['disagreements'])
