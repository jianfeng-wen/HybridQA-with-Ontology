"""Column ledger: every table column must be abstracted or explicitly rejected."""
from fibo_hybridqa.column_ledger_v6 import audit_columns, identity_properties, ledger, summarize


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
        {'id': 'c3', 'row': 0, 'column': 3, 'raw_text': 'Mascot'},
        {'id': 'c4', 'row': 1, 'column': 0, 'raw_text': 'Alpha FC'}]}}
    return schema, source


def test_identity_properties_collects_declared_keys():
    schema, _ = world()
    assert identity_properties(schema) == {'clubName'}


def test_ledger_classifies_data_object_identity_and_missing_columns():
    schema, source = world()
    entries = {entry.header: entry for entry in ledger(schema, source)}
    assert entries['Founded year'].disposition == 'data_property'
    assert entries['Home ground'].disposition == 'object_property'
    assert entries['Mascot'].disposition == 'unclassified'
    assert entries['Mascot'].detail.startswith('no Schema element')


def test_short_or_unrelated_headers_do_not_match_by_accident():
    schema, source = world()
    source['table']['cells'].append({'id': 'c9', 'row': 0, 'column': 4, 'raw_text': 'From'})
    schema['data_properties'].append({'id': 'mountainRangeDirection', 'domain': 'MountainRange',
                                      'datatype': 'string',
                                      'label': 'direction from the summit'})
    entries = {entry.header: entry for entry in ledger(schema, source)}
    # "From" is a generic word: it must not be "abstracted" by an unrelated property
    assert entries['From'].disposition == 'unclassified'


def test_identity_column_wins_over_data_property():
    schema, source = world()
    source['table']['cells'] = [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Rank'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Club name'},
        {'id': 'c2', 'row': 1, 'column': 0, 'raw_text': '1'},
        {'id': 'c3', 'row': 1, 'column': 1, 'raw_text': 'Alpha FC'}]
    entries = {entry.header: entry for entry in ledger(schema, source)}
    assert entries['Club name'].disposition == 'identity'


def test_ambiguous_when_both_kinds_match():
    schema, source = world()
    schema['data_properties'].append({'id': 'homeGroundLabel', 'domain': 'Club',
                                      'datatype': 'string', 'label': 'home ground label'})
    entries = {entry.header: entry for entry in ledger(schema, source)}
    assert entries['Home ground'].disposition == 'ambiguous'


def test_from_patch_and_missing_facts_are_reported():
    schema, source = world()
    base = {'data_properties': [{'id': 'clubName'}], 'object_properties': []}
    graph = {'entities': [{'id': 'c', 'class_id': 'Club'}], 'object_facts': [], 'data_facts': []}
    record = audit_columns(schema, source, graph, base)
    summary = record['summary']
    assert 'clubFoundedYear' in summary['from_patch']
    assert 'Founded year' in summary['classified_without_facts']
    assert summary['status'] == 'gap'


def test_summarize_complete_when_every_column_is_classified():
    schema = {'classes': [{'id': 'Club', 'parents': []}],
              'object_properties': [],
              'data_properties': [{'id': 'clubFoundedYear', 'domain': 'Club',
                                   'datatype': 'integer', 'label': 'founded year'}]}
    source = {'table': {'header_rows': [0], 'cells': [
        {'id': 'c0', 'row': 0, 'column': 0, 'raw_text': 'Club'},
        {'id': 'c1', 'row': 0, 'column': 1, 'raw_text': 'Founded year'}]}}
    summary = summarize(ledger(schema, source))
    assert summary['status'] == 'complete' and summary['unclassified'] == []
