"""Isolated saved-graph evidence/reranking probe. Never alters pilot results."""
import argparse
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

from fastembed.rerank.cross_encoder import TextCrossEncoder
from fibo_hybridqa import candidate_evidence_v6 as evidence
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.oak_runtime_v6 import run_function
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read, sha, score


def probe(pilot, sequence, output, model_cache):
    if output.exists():
        raise ValueError('Use a new output directory for each probe')
    output.mkdir(parents=True)
    watched = {str(p): sha(p) for p in pilot.rglob('*.json')}
    sources, questions, references, metric = load_inputs()
    question = questions[sequence - 1]
    source = sources[question['context_id']]
    folder = pilot / 'train/questions' / f'{sequence:03d}'
    schema, graph = read(folder / 'schema_adopted.json'), read(folder / 'graph_adopted.json')
    functions = read(folder / 'functions_adopted.json')
    trace = read(folder / 'candidate/agent_trace.json') if (folder / 'candidate/agent_trace.json').exists() else read(folder / 'initial/agent_trace.json')
    event = next(e for e in reversed(trace['events']) if 'trace' in e.get('observation', {}))
    observation = event['observation']
    function = next(f for f in functions if f['id'] == observation['function_id'])
    arguments = observation['parameter_extraction']['arguments']
    observed = run_function(function, arguments, schema, graph)
    collections = [r['value']['entities'] for r in observed['trace']
                   if isinstance(r.get('value'), dict) and 'entities' in r['value']]
    if not collections or observed['kind'] != 'list':
        raise ValueError('Probe expects a list answer produced by entity traversal')
    start_ids = [e['id'] for e in collections[0]]
    candidate_ids = [e['id'] for e in collections[-1]]
    predicates = {predicate for step in function['steps'] if step['operator'] == 'traverse_relations'
                  for predicate in step['arguments'].get('relation_types', []) if isinstance(predicate, str)}
    if any(step['arguments'].get('direction', 'outgoing') != 'outgoing'
           for step in function['steps'] if step['operator'] == 'traverse_relations'):
        raise ValueError('This isolated probe currently supports outgoing traversal chains only')
    packets = evidence.candidate_packets(source, graph, start_ids, candidate_ids, predicates)
    dataset = evidence.provenance_dataset(packets)
    provenance = evidence.validate_provenance(dataset)
    dataset.serialize(output / 'source_assertions.trig', format='trig')
    s.save(output / 'candidate_packets.json', packets)
    s.save(output / 'provenance_validation.json', provenance)
    decision = evidence.assess_candidates(packets)
    s.save(output / 'evidence_decision.json', decision)
    print('CANDIDATES', decision['candidate_labels'], 'STATUS', decision['status'], flush=True)
    encoder = TextCrossEncoder(model_name='Xenova/ms-marco-MiniLM-L-6-v2',
                              cache_dir=str(model_cache), threads=2)
    ranking = evidence.rank_candidates(question['question'], packets, encoder)
    # Inspect untruncated pair lengths without mutating the inference tokenizer.
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_str(encoder.model.tokenizer.to_str())
    tokenizer.no_padding()
    tokenizer.no_truncation()
    input_lengths = {p['candidate_id']: len(tokenizer.encode(question['question'], p['ranking_text']).ids)
                     for p in packets}
    maximum = encoder.model.tokenizer.truncation['max_length']
    if any(length > maximum for length in input_lengths.values()):
        raise ValueError('Candidate packet exceeds model context; do not silently compare truncated evidence')
    reversed_ranking = evidence.rank_candidates(question['question'], list(reversed(packets)), encoder)
    reversed_scores = {r['candidate_id']: r['score'] for r in reversed_ranking}
    invariant = all(abs(r['score'] - reversed_scores[r['candidate_id']]) < 1e-5 for r in ranking)
    # Ablation: linked prose only vs table only. No source type is given priority.
    ablations = {}
    for mode in ('table_only', 'text_only'):
        variant = deepcopy(packets)
        for packet in variant:
            if mode == 'text_only':
                packet['ranking_text'] = '\n'.join(dict.fromkeys(p['text'] for p in packet['passages']))
            else:
                packet['ranking_text'] = '\n'.join(' | '.join(c['raw_text'] for c in packet['cells'] if c['row'] == row)
                                                 for row in packet['table_rows'])
        ablations[mode] = evidence.rank_candidates(question['question'], variant, encoder)
    s.save(output / 'reranking.json', {'model': encoder.model_name, 'ranking': ranking,
        'input_order_invariant': invariant, 'ablations': ablations,
        'untruncated_pair_tokens': input_lengths, 'model_context_tokens': maximum,
        'scores_are_probabilities': False, 'top1_is_uniqueness_proof': False})
    print('RANKING', json.dumps(ranking, ensure_ascii=False), flush=True)
    # Gold is read only AFTER all candidate construction, diagnostics and ranking.
    baseline = {'answer': {'kind': observed['kind'], 'value': observed['value']}, 'abstained': False}
    top1 = {'answer': {'kind': 'list', 'value': [ranking[0]['label']]}, 'abstained': False}
    evaluation = {'baseline': score(baseline, references[question['id']], metric),
        'exploratory_rerank_top1': score(top1, references[question['id']], metric),
        'strict_evidence_policy': 'abstain / review required; no unique answer selected',
        'uses_gold_for_selection': False, 'not_new_training_accuracy': True}
    s.save(output / 'evaluation.json', evaluation)
    unchanged = watched == {str(p): sha(p) for p in pilot.rglob('*.json')}
    if not unchanged:
        raise RuntimeError('Historical pilot files changed during probe')
    s.save(output / 'manifest.json', {'scope': 'isolated saved-graph candidate evidence probe',
        'question': question['question'], 'sequence': sequence, 'pilot': str(pilot),
        'historical_json_unchanged': unchanged, 'source_and_graph_unchanged': True,
        'model': encoder.model_name, 'model_license': 'Apache-2.0',
        'code_sha256': {str(Path(__file__).relative_to(ROOT)): sha(Path(__file__)),
                        'src/fibo_hybridqa/candidate_evidence_v6.py': sha(Path(evidence.__file__))},
        'model_file_sha256': {str(p.relative_to(model_cache)): sha(p) for p in model_cache.rglob('*') if p.is_file() and p.suffix in ('.onnx', '.json', '.txt')},
        'finished_at': datetime.now().astimezone().isoformat()})
    print('EVALUATION', json.dumps(evaluation, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--pilot', type=Path, required=True)
    parser.add_argument('--sequence', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--model-cache', type=Path, required=True)
    args = parser.parse_args()
    probe(args.pilot, args.sequence, args.output, args.model_cache)
