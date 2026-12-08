from collections import Counter
from types import SimpleNamespace
import numpy as np
import pytest

from fibo_hybridqa.multikind_retrieval import MultiKindRetriever, validate, PROMPT


def fixture():
    retriever = object.__new__(MultiKindRetriever)
    retriever.terms = [{'iri': 'urn:class', 'kinds': ['class'], 'labels': ['fee']},
                       {'iri': 'urn:object', 'kinds': ['object_property'], 'labels': ['has fee']},
                       {'iri': 'urn:data', 'kinds': ['data_property'], 'labels': ['numeric value']},
                       {'iri': 'urn:annotation', 'kinds': ['annotation_property'], 'labels': ['annotation']}]
    retriever.matrix = np.array([[1, 0], [0, 1], [0, 1], [0, 1]], dtype=np.float32)
    retriever.counts = [Counter({'fee': 1}), Counter({'fee': 1}), Counter({'value': 1}), Counter({'fee': 1})]
    retriever.lengths = np.array([1, 1, 1, 1])
    retriever.avg = 1
    retriever.idf = {'fee': 1, 'value': 1}
    retriever.embedder = SimpleNamespace(query_embed=lambda q: iter([np.array([0., 1.], dtype=np.float32)]))
    return retriever


def test_types_filter_before_channel_rank_and_annotation_is_excluded():
    r = fixture()
    _, _, scores = r.score({'label': 'fee', 'semantic_role': 'metric', 'evidence': []})
    assert r.ranked(scores, ['class'])['dense'][0]['iri'] == 'urn:class'
    both = r.ranked(scores, ['class', 'object_property', 'data_property'])
    assert both['dense'][0]['iri'] == 'urn:data'  # deterministic IRI tie break
    assert len(both['dense']) == 3
    assert all(c['iri'] != 'urn:annotation' for c in both['rrf'])
    assert r.ranked(scores, ['object_property'])['rrf'][0]['iri'] == 'urn:object'
    with pytest.raises(ValueError):
        r.ranked(scores, ['annotation_property'])


def test_query_remains_identical_and_vector_is_normalized():
    r = fixture()
    item = {'label': 'fee', 'semantic_role': 'metric', 'evidence': [{'quote': 'x'*1000}]}
    query, vector, _ = r.score(item)
    assert query == 'fee. '+'x'*900+'. '
    assert np.isclose(np.linalg.norm(vector), 1)


def test_property_cannot_be_accepted_as_class_equivalence_or_without_usage():
    packet = [{'concept_id': 'a', 'semantic_role': 'metric', 'evidence': [{'source': 'p0', 'quote': 'service fee'}],
               'candidates': [{'iri': 'urn:fee', 'kinds': ['object_property']}]}]
    d = {'concept_id': 'a', 'decision': 'select_reference', 'selected_iri': 'urn:fee',
         'mapping_relation': 'property_reference', 'property_usage': '对象是服务，值是费用对象',
         'rationale': 'source supports relation', 'source_evidence_ids': ['p0']}
    assert validate({'decisions': [d]}, packet) == [d]
    for changes in ({'mapping_relation': 'exact_reference'}, {'property_usage': None},
                    {'selected_iri': 'urn:invented'}, {'source_evidence_ids': ['missing']}):
        with pytest.raises(ValueError):
            validate({'decisions': [{**d, **changes}]}, packet)
    assert 'This run ONLY accepts class' not in PROMPT
    assert 'property_reference' in PROMPT
