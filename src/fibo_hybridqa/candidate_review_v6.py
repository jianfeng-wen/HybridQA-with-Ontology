"""Opt-in post-answer evidence diagnostics. Never rewrites an Agent answer."""
from functools import lru_cache
import hashlib
from pathlib import Path

from . import candidate_evidence_v6 as evidence
from . import sequential_schema_v4 as s

MODEL = 'Xenova/ms-marco-MiniLM-L-6-v2'


@lru_cache(maxsize=2)
def encoder_at(cache):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    return TextCrossEncoder(MODEL, cache_dir=cache, threads=2, local_files_only=True)


def configuration(cache):
    """Fail before paid training if the optional local model is unavailable."""
    cache = str(Path(cache).resolve())
    encoder = encoder_at(cache)
    list(encoder.rerank('model readiness', ['local evidence']))
    files = {str(p.relative_to(cache)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(Path(cache).rglob('*')) if p.is_file() and p.suffix in ('.onnx', '.json', '.txt')}
    if not any(name.endswith('.onnx') for name in files):
        raise ValueError('Local reranker model artifacts are missing')
    from importlib.metadata import version
    return {'enabled': True, 'version': 'candidate-evidence-review-v1', 'model': MODEL,
            'cache_dir': cache, 'model_file_sha256': files, 'automatic_answer_selection': False,
            'package_versions': {name: version(name) for name in ('fastembed','onnxruntime','rdflib','pyshacl','tokenizers')},
            'max_candidates': 32, 'ranking_context_policy': 'skip_overlength_without_truncation'}


def extract_context(trace, functions):
    """Only diagnose candidates proven to be the actual final projection input.

    Other DSL shapes are explicitly unsupported, rather than guessed from labels.
    """
    if not trace.get('answer') or trace['answer']['kind'] != 'list':
        return None, 'not_a_list_answer'
    if len(trace.get('support_result_ids', [])) != 1:
        return None, 'multiple_or_missing_support_results'
    result_id = trace['support_result_ids'][0]
    event = next((e for e in trace['events'] if e.get('observation', {}).get('result_id') == result_id), None)
    if not event:
        return None, 'missing_support_event'
    observation = event['observation']
    function = next((f for f in functions if f['id'] == observation.get('function_id')), None)
    if not function:
        return None, 'missing_function_definition'
    step = next(st for st in function['steps'] if st['id'] == function['output_step'])
    # A declared name property is also allowed; it must match each entity name.
    if step['operator'] != 'column_values':
        return None, 'output_is_not_entity_name_projection'
    ref = step['arguments'].get('items', {})
    if not isinstance(ref, dict) or set(ref) != {'$step'}:
        return None, 'unsupported_projection_reference'
    actual = {st['step_id']: st.get('value') for st in observation.get('trace', [])}
    rows = actual.get(ref['$step'])
    if not isinstance(rows, dict) or not isinstance(rows.get('entities'), list):
        return None, 'projection_input_is_not_entity_collection'
    rows = rows['entities']; field = step['arguments']['field']
    values = [row.get('properties', {}).get(field) for row in rows]
    if not rows or any(not isinstance(value, str) or not value.strip() for value in values):
        return None, 'projection_values_are_not_entity_labels'
    if values != observation.get('value') or trace['answer']['value'] != values:
        return None, 'agent_answer_differs_from_full_projection'
    # Non-name text properties must demonstrably identify the observed entity.
    if any(row['properties'].get('name') != value for row, value in zip(rows, values)):
        return None, 'projection_is_not_canonical_entity_name'
    collections = [st['value']['entities'] for st in observation['trace']
                   if isinstance(st.get('value'), dict) and isinstance(st['value'].get('entities'), list)]
    if not collections or not collections[0]:
        return None, 'missing_lookup_start'
    traversals = [st for st in function['steps'] if st['operator'] == 'traverse_relations']
    if any(st['arguments'].get('direction', 'outgoing') != 'outgoing' for st in traversals):
        return None, 'incoming_or_bidirectional_path_not_supported'
    predicates = {predicate for st in traversals for predicate in st['arguments'].get('relation_types', [])
                  if isinstance(predicate, str)}
    return {'start_ids': [row['id'] for row in collections[0]],
            'candidate_ids': [row['id'] for row in rows], 'predicates': sorted(predicates),
            'function_id': function['id'], 'result_id': result_id}, None


def _audit(question, source, graph, functions, trace, folder, config):
    if not config or not config.get('enabled'):
        return None
    base = {'enabled': True, 'version': config['version'], 'answer_changed': False,
            'automatic_answer_selection': False}
    context, reason = extract_context(trace, functions)
    if context is None:
        result = {**base, 'status': 'not_applicable', 'reason': reason}
        s.save(folder / 'candidate_evidence_review.json', result)
        return result
    if len(context['candidate_ids']) > config['max_candidates']:
        result = {**base, 'status': 'skipped_candidate_limit', 'context': context}
        s.save(folder / 'candidate_evidence_review.json', result)
        return result
    frozen = s.digest([graph, functions, trace])
    packets = evidence.candidate_packets(source, graph, context['start_ids'],
                                         context['candidate_ids'], context['predicates'])
    s.save(folder / 'candidate_evidence_packets.json', packets)
    dataset = evidence.provenance_dataset(packets)
    validation = evidence.validate_provenance(dataset)
    dataset.serialize(folder / 'candidate_evidence_sources.trig', format='trig')
    decision = evidence.assess_candidates(packets)
    pending_source_review = (len([p for p in packets if p['grounded']]) > 1
                             and bool(decision['source_warnings']))
    ranking = {'status': 'not_run', 'model': config['model']}
    rankable = [p for p in packets if p.get('grounded') and p.get('ranking_text')]
    if len(rankable) >= 2:
        from tokenizers import Tokenizer
        encoder = encoder_at(config['cache_dir'])
        # Initialize tokenization only; use a clone to measure before inference.
        list(encoder.rerank('context readiness', ['local evidence']))
        tokenizer = Tokenizer.from_str(encoder.model.tokenizer.to_str())
        tokenizer.no_padding(); tokenizer.no_truncation()
        lengths = {p['candidate_id']: len(tokenizer.encode(question, p['ranking_text']).ids) for p in rankable}
        limit = encoder.model.tokenizer.truncation['max_length']
        ranking.update(pair_tokens=lengths, context_limit=limit)
        if max(lengths.values()) > limit:
            ranking['status'] = 'skipped_context_limit'
        else:
            ranking.update(status='completed', candidates=evidence.rank_candidates(question, rankable, encoder),
                           scores_are_probabilities=False, proves_unique_answer=False)
    result = {**base, 'status': 'completed', 'context': context,
        'decision': decision, 'provenance_validation': validation, 'ranking': ranking,
        'pending_source_identity_review': pending_source_review,
        'candidates': [{'candidate_id': p['candidate_id'], 'label': p['label'], 'grounded': p['grounded'],
                        'path_fact_ids': [f['id'] for f in p['path']],
                        'evidence_fact_ids': [f['id'] for f in p.get('facts', [])]} for p in packets],
        'interpretation': 'Multiple graph candidates are not by themselves task ambiguity: check the full question, plural answers, and all constraints. Source-link warnings do not prove contradiction. Ranking is advisory only.'}
    if s.digest([graph, functions, trace]) != frozen:
        raise RuntimeError('Candidate evidence audit mutated the kernel or answer')
    s.save(folder / 'candidate_evidence_review.json', result)
    return result


def audit(question, source, graph, functions, trace, folder, config):
    try:
        return _audit(question, source, graph, functions, trace, folder, config)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        result = {'enabled': True, 'status': 'diagnostic_failed', 'answer_changed': False,
                  'error': str(exc)[:1200], 'error_type': type(exc).__name__}
        s.save(folder / 'candidate_evidence_review.json', result)
        return result
