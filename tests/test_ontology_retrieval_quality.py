from copy import deepcopy
import pytest
from fibo_hybridqa.ontology_retrieval_quality import validate_decisions, apply_proposals, evaluate_reference


def test_pure_rrf_does_not_inherit_exact_label_promotion():
    import numpy as np
    from types import SimpleNamespace
    from fibo_hybridqa.ontology_retrieval_quality import rank_methods
    terms = [{'iri': 'urn:a', 'kinds': ['class']}, {'iri': 'urn:b', 'kinds': ['class']}]
    retriever = SimpleNamespace(terms=terms, embedder=SimpleNamespace(vector=np.array([1., 0.])),
                               matrix=np.array([[1., 0.], [0., 1.]]))
    retriever.retrieve = lambda item, limit: {'routing': {'target_kind': 'class'}, 'candidates': [
        {**terms[0], 'channel_ranks': {'exact_label': 1, 'dense': 50}, 'rrf_score': 0.009091},
        {**terms[1], 'channel_ranks': {'dense': 1, 'bm25': 1}, 'rrf_score': 0.032787}]}
    baseline = SimpleNamespace(retrieve=lambda text, limit: [])
    result = rank_methods(retriever, baseline, {'label': 'a'})
    assert result['dense'][0]['iri'] == 'urn:a'
    assert result['rrf'][0]['iri'] == 'urn:b'
    assert 'exact_label' not in result['rrf'][1]['channel_ranks']


def sample():
    packet = [{'concept_id': 'a', 'semantic_role': 'metric', 'evidence': [{'source': 'r0c0', 'quote': 'income'}],
               'candidates': [{'iri': 'urn:income', 'kinds': ['class']}]}]
    decision = {'concept_id': 'a', 'decision': 'select_reference', 'selected_iri': 'urn:income',
                'mapping_relation': 'exact_reference', 'source_evidence_ids': ['r0c0'], 'rationale': 'definition matches'}
    return packet, decision


def test_reviewer_cannot_invent_iri_source_or_assign_metric_type():
    packet, d = sample()
    assert validate_decisions({'decisions': [d]}, packet) == [d]
    for changes in ({'selected_iri': 'urn:invented'}, {'source_evidence_ids': ['missing']},
                    {'mapping_relation': 'type_assignment'}, {'decision': 'uncertain'}):
        with pytest.raises(ValueError):
            validate_decisions({'decisions': [{**d, **changes}]}, packet)


def test_proposals_preserve_constraints_and_original_and_do_not_assert_axioms():
    _, d = sample()
    schema = {'vocabulary': [{'id': 'a', 'external_reference': None}], 'unresolved': [],
              'instance_constraints': {'currency': 'reject_unknown'}, 'classes': [{'name': 'Observation'}]}
    original = deepcopy(schema)
    updated = apply_proposals(schema, [d])
    assert schema == original
    assert updated['instance_constraints'] == schema['instance_constraints']
    assert updated['classes'] == schema['classes']
    assert updated['vocabulary'][0]['alignment']['logical_effect'] == 'annotation_only'
    assert updated['status'] == 'candidate_model_reviewed_not_frozen'
    with pytest.raises(ValueError):
        apply_proposals(schema, [])


def test_no_independent_reference_means_no_accuracy_claim_and_relation_is_scored():
    _, d = sample()
    records = [{'concept_id': 'a', 'split': 'evaluation', 'methods': {m: [{'iri': 'urn:income'}] for m in ['lexical', 'dense', 'rrf']}}]
    ref = {'items': [{'concept_id': 'a', 'annotation_status': 'pending', 'reference_status': 'match_available',
                      'expected_iris': ['urn:income'], 'expected_relations': {'urn:income': ['exact_reference']}}]}
    assert evaluate_reference(records, ref)['all']['methods']['dense']['recall_at_5'] is None
    ref['items'][0]['annotation_status'] = 'human_verified'
    ref['items'][0].update(annotator='test reviewer', rationale='checked definition')
    scores = evaluate_reference(records, ref, {'dense': [d]})['all']['methods']['dense']
    assert scores['recall_at_5'] == scores['mapping_precision'] == 1
    wrong = {**d, 'mapping_relation': 'related_reference'}
    assert evaluate_reference(records, ref, {'dense': [wrong]})['all']['methods']['dense']['mapping_precision'] == 0
