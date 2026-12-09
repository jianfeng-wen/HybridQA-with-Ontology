from copy import deepcopy

import pytest
from rdflib import RDF
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID

from fibo_hybridqa.candidate_evidence_v6 import (
    EV, assess_candidates, candidate_packets, provenance_dataset, rank_candidates,
    source_link_warnings, validate_provenance)


def fixture():
    cells = [{'id': 'a', 'row': 1, 'column': 0, 'raw_text': 'Alpha'},
             {'id': 'av', 'row': 1, 'column': 1, 'raw_text': 'Venue A'},
             {'id': 'b', 'row': 2, 'column': 0, 'raw_text': 'Beta'},
             {'id': 'bv', 'row': 2, 'column': 1, 'raw_text': 'Venue B'}]
    source = {'table': {'cells': cells}, 'paragraphs': [
        {'id': 'p1', 'kind': 'linked_passage', 'linked_cells': ['av'], 'text': 'A venue in Town.'},
        {'id': 'p2', 'kind': 'linked_passage', 'linked_cells': ['bv'], 'text': 'A venue in Town.'}]}
    graph = {'entities': [{'id': e, 'label': label, 'evidence': []}
                         for e, label in [('city', 'Town'), ('A', 'Alpha'), ('B', 'Beta')]],
             'object_facts': [{'id': 'e1', 'subject': 'city', 'predicate': 'has_team', 'object': 'A',
                               'evidence': [{'source_id': 'a', 'quote': 'Alpha'}]},
                              {'id': 'e2', 'subject': 'city', 'predicate': 'has_team', 'object': 'B',
                               'evidence': [{'source_id': 'b', 'quote': 'Beta'}]}], 'data_facts': []}
    return source, graph


def test_candidate_packets_preserve_sources_and_do_not_merge_duplicate_bodies():
    source, graph = fixture(); original = deepcopy((source, graph))
    packets = candidate_packets(source, graph, ['city'], ['B', 'A'], ['has_team'])
    assert [p['label'] for p in packets] == ['Alpha', 'Beta']
    assert packets[0]['table_rows'] == [1] and packets[1]['table_rows'] == [2]
    assert [p['id'] for p in packets[0]['passages']] == ['p1']
    warning = source_link_warnings(source)[0]
    assert not warning['automatically_merge_entities'] and not warning['proves_contradiction']
    assert assess_candidates(packets)['status'] == 'ambiguous_multiple_source_backed_candidates'
    assert (source, graph) == original


def test_bad_quote_or_no_path_is_not_accepted_as_supported():
    source, graph = fixture()
    graph['object_facts'][0]['evidence'][0]['quote'] = 'invented'
    packets = candidate_packets(source, graph, ['city'], ['A', 'B'], ['has_team'])
    assert not packets[0]['grounded'] and packets[1]['grounded']
    assert assess_candidates(packets)['status'] == 'needs_evidence_review'
    packets = candidate_packets(source, graph, ['city'], ['A'], ['unexecuted_relation'])
    assert packets[0]['status'] == 'no_executed_graph_path'


def test_named_graphs_and_shacl_detect_missing_provenance():
    source, graph = fixture()
    packets = candidate_packets(source, graph, ['city'], ['A', 'B'], ['has_team'])
    dataset = provenance_dataset(packets)
    assert validate_provenance(dataset)['conforms']
    assert len(list(dataset.quads((None, None, None, None)))) > 2
    metadata = dataset.graph(DATASET_DEFAULT_GRAPH_ID)
    claim = next(metadata.subjects(RDF.type, EV.Assertion))
    metadata.remove((claim, EV.source, None))
    assert not validate_provenance(dataset)['conforms']


def test_ranking_cannot_override_evidence_decision():
    source, graph = fixture()
    packets = candidate_packets(source, graph, ['city'], ['A', 'B'], ['has_team'])
    class Encoder:
        def rerank(self, question, documents):
            return [99 if 'Candidate: Alpha' in d else -99 for d in documents]
    ranking = rank_candidates('Question', packets, Encoder())
    assert ranking[0]['label'] == 'Alpha'
    assert assess_candidates(packets)['selected_answer'] is None
    assert assess_candidates(packets)['status'].startswith('ambiguous')


def test_duplicate_prose_under_same_label_is_not_called_a_conflict():
    source, _ = fixture()
    source['table']['cells'][3]['raw_text'] = 'Venue A'
    assert source_link_warnings(source) == []


def test_reranker_wrong_length_fails_explicitly():
    class Encoder:
        def rerank(self, *a): return []
    with pytest.raises(ValueError, match='one score per candidate'):
        rank_candidates('', [{'ranking_text': 'text'}], Encoder())
