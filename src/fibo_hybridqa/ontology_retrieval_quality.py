"""Real-source retrieval comparison and explicit, reviewable schema annotations.

No expected labels enter retrieval or model review. Model selections are proposals,
never human gold or OWL equivalence/type assertions.
"""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import numpy as np

from .alignment import CandidateRetriever
from .hybrid_retrieval import HybridRetriever, MODEL

METHODS = ('lexical', 'dense', 'rrf')
RELATIONS = {'exact_reference', 'broader_reference', 'related_reference', 'type_assignment'}
PROMPT = """Review mappings from source-backed financial vocabulary entries to ontology candidates.
Return JSON {"decisions":[{"concept_id":"...","decision":"select_reference|no_suitable_candidate|uncertain","selected_iri":null,"mapping_relation":null,"rationale":"简洁中文解释","source_evidence_ids":["..."]}]}.
Exactly one decision for each concept. Select only an offered IRI; cite at least one evidence source from that concept.
Candidates are shuffled into IRI order, not relevance order. Use definitions, modeling kind and original evidence.
This run ONLY accepts class references: selected candidate MUST have 'class' in kinds. NEVER select an object_property/data_property,
even as related_reference. Some legacy shortlists contain only properties: reject those shortlists, do not select a property.
Relations: exact_reference = same financial meaning and modeling role; broader_reference = a genuine broader meaning;
related_reference = useful association but not equivalence; type_assignment = a subject instance belongs to the offered class.
A reported metric/amount is not a financial instrument, contract, organization, payment or asset merely because words overlap.
Do not equate net income with earnings per share, cashflow with cash, capex with capital lease, or scale with currency.
Unspecified dollar symbols do not identify USD. A scale-only phrase is not a currency or monetary amount class.
Company/Group may have an organization type, but identity is not established. Broad classes are not exact metric definitions.
If only remotely associated candidates exist, choose no_suitable_candidate or uncertain; no_suitable_candidate only rejects this shortlist,
NOT all of FIBO. For nonselection selected_iri and mapping_relation must be null. For selection relation must be one of the four above.
All decisions are model proposals requiring independent review. Do not invent facts or missing definitions."""


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


class RecordingEmbedder:
    def __init__(self, delegate):
        self.delegate = delegate

    def query_embed(self, text):
        self.vector = np.asarray(next(self.delegate.query_embed(text)), dtype=np.float32)
        yield self.vector


def rank_methods(retriever, baseline, item, top_k=10):
    # HybridRetriever already validates vector and index hashes. Record its single
    # query vector so dense-only uses exactly the same semantic query as RRF.
    hybrid = retriever.retrieve(item, len(retriever.terms))
    vector = retriever.embedder.vector
    vector = vector / max(float(np.linalg.norm(vector)), 1e-12)
    scores = retriever.matrix @ vector
    kind = hybrid['routing']['target_kind']
    allowed = [i for i, term in enumerate(retriever.terms) if kind in term['kinds']]
    dense_order = sorted(allowed, key=lambda i: (-float(scores[i]), retriever.terms[i]['iri']))
    # Explicit PURE RRF: remove the old exact-label promotion. Its score already
    # contains only BM25/dense/name rank contributions, never exact-label bonus.
    candidates = []
    for candidate in hybrid['candidates']:
        ranks = {k: v for k, v in candidate['channel_ranks'].items() if k in {'bm25', 'dense', 'name'}}
        if ranks:
            candidates.append({**candidate, 'channel_ranks': ranks,
                               'rrf_score': sum(1 / (60 + v) for v in ranks.values())})
    fused = sorted(candidates, key=lambda c: (-c['rrf_score'], c['iri']))
    return {
        'lexical': baseline.retrieve(item['label'], 5),
        'dense': [{**retriever.terms[i], 'dense_cosine': float(scores[i])} for i in dense_order[:top_k]],
        'rrf': fused[:top_k],
    }


def prepare(root, output):
    root, output = Path(root), Path(output)
    index = root / 'outputs/fibo_index_complete.json'
    candidates = root / 'outputs/six_arm_35_15/run/train/fibo_candidates.json'
    schema_path = root / 'outputs/six_arm_35_15/run/train/schema.json'
    source_path = root / 'outputs/six_arm_35_15/prepared/train/sources.jsonl'
    sources = {s['context_id']: s for s in map(json.loads, source_path.read_text(encoding='utf-8').splitlines())}
    concepts = json.loads(candidates.read_text(encoding='utf-8'))
    contexts = sorted(sources, key=lambda c: hashlib.sha256(c.encode()).hexdigest())
    dev = set(contexts[:max(1, len(contexts) * 3 // 10)])
    retriever = HybridRetriever(index, root / 'outputs/hybrid_vectors', root / 'data/models')
    retriever.embedder = RecordingEmbedder(retriever.embedder)
    baseline = CandidateRetriever(index)
    records, references = [], []
    label_splits = {}
    for c in concepts:
        source = sources[c['context_id']]
        # Keep literal source evidence; no model interpretation or question/answer.
        evidence = list(c['evidence'])
        for p in source['paragraphs']:
            evidence.append({'source': p['id'], 'quote': p['text']})
        item = {k: c[k] for k in ('concept_id', 'label', 'semantic_role', 'context_id')}
        item['split'] = 'development' if c['context_id'] in dev else 'evaluation'
        item['evidence'] = evidence
        item['target_kind'] = 'class'
        # Original mention plus first source paragraphs, bounded equally across
        # dense and fusion. Review receives the complete source evidence.
        found = rank_methods(retriever, baseline, item)
        records.append({**item, 'methods': found})
        label_splits.setdefault(c['label'].casefold().strip(), set()).add(item['split'])
        references.append({**item, 'annotation_status': 'pending', 'annotator': None,
                           'reference_status': 'unreviewed', 'expected_iris': [],
                           'expected_relations': {}, 'rationale': '',
                           'scope': 'candidate_reference_only_not_owl_equivalence'})
    overlap = sorted(k for k, v in label_splits.items() if len(v) > 1)
    manifest = {'version': 'real-source-retrieval-v1', 'model': MODEL, 'concept_count': len(records),
                'context_count': len(sources), 'methods': list(METHODS), 'top_k': 10,
                'legacy_max_candidates': 5, 'rrf_channels': ['bm25', 'dense', 'name'],
                'rrf_constant': 60, 'channel_window': 50, 'exact_label_promotion': False,
                'implementation_sha256': sha(__file__),
                'target_kind': 'class', 'input_hashes': {p.relative_to(root).as_posix(): sha(p) for p in (index, candidates, schema_path, source_path)},
                'split_by': 'context_id_sha256_first_30_percent_development',
                'cross_split_labels': overlap,
                'limitations': ['No independent human gold yet; quality metrics must stay null until annotated.',
                                'Context split is an engineering partition, not independent held-out proof; repeated labels are listed.',
                                'Legacy is label-only/untyped/max5; dense and RRF use context and class routing. Comparison is end-to-end, not isolated embedding effect.',
                                'RRF also fuses a fuzzy-name channel; separate BM25/name ablations needed to isolate contributions.',
                                'All current vocabulary inputs request class candidates; generic property alignment is outside this run.']}
    write(output / 'manifest.json', manifest)
    write(output / 'retrieval_comparison.json', records)
    if not (output / 'reference_annotations.json').exists():
        write(output / 'reference_annotations.json', {'index_sha256': sha(index), 'items': references})
    return records


def review_packet(records, method):
    return [{'concept_id': r['concept_id'], 'label': r['label'], 'semantic_role': r['semantic_role'],
             'evidence': r['evidence'], 'candidates': sorted([
                 {k: c.get(k, []) for k in ('iri', 'labels', 'definitions', 'kinds', 'parents', 'domains', 'ranges')}
                 for c in r['methods'][method]], key=lambda c: c['iri'])} for r in records]


def validate_decisions(value, packet):
    if set(value) != {'decisions'} or not isinstance(value['decisions'], list):
        raise ValueError('Expected decisions array')
    lookup = {x['concept_id']: x for x in packet}
    seen = set()
    for d in value['decisions']:
        key = d['concept_id']
        if key not in lookup or key in seen:
            raise ValueError('Unknown/duplicate concept')
        seen.add(key)
        if d['decision'] not in {'select_reference', 'no_suitable_candidate', 'uncertain'}:
            raise ValueError('Invalid decision')
        if not d.get('rationale', '').strip():
            raise ValueError('Rationale required')
        evidence = {x.get('source', x.get('source_id')) for x in lookup[key]['evidence']}
        if not d.get('source_evidence_ids') or not set(d['source_evidence_ids']) <= evidence:
            raise ValueError('Unknown evidence')
        if d['decision'] == 'select_reference':
            candidates = {c['iri']: c for c in lookup[key]['candidates']}
            if d['selected_iri'] not in candidates or d['mapping_relation'] not in RELATIONS:
                raise ValueError('Invalid selected IRI/relation')
            if 'class' not in candidates[d['selected_iri']]['kinds']:
                raise ValueError('Vocabulary currently requires class reference')
            if d['mapping_relation'] == 'type_assignment' and lookup[key]['semantic_role'] != 'subject':
                raise ValueError('Only subject instances may receive type_assignment')
        elif d.get('selected_iri') is not None or d.get('mapping_relation') is not None:
            raise ValueError('Nonselection cannot assert mapping')
    if seen != set(lookup):
        raise ValueError('Missing decisions')
    return value['decisions']


def apply_proposals(schema, decisions):
    result = deepcopy(schema)
    lookup = {d['concept_id']: d for d in decisions}
    vocabulary_ids = {v['id'] for v in result['vocabulary']}
    if set(lookup) != vocabulary_ids or len(lookup) != len(decisions):
        raise ValueError('Decisions must cover vocabulary exactly once')
    unresolved = []
    for v in result['vocabulary']:
        d = lookup[v['id']]
        v['external_reference'] = d['selected_iri']
        v['review_decision'] = d['decision']
        v['alignment'] = {'mapping_relation': d['mapping_relation'], 'review_status': 'model_proposed_not_human_verified',
                          'rationale': d['rationale'], 'source_evidence_ids': d['source_evidence_ids'],
                          'logical_effect': 'annotation_only'}
        if d['decision'] != 'select_reference':
            unresolved.append({'concept_id': v['id'], 'reason': d['rationale']})
    result['unresolved'] = unresolved
    result['status'] = 'candidate_model_reviewed_not_frozen'
    result['limitations'] = result.get('limitations', []) + ['These external references are model-proposed annotations, not OWL semantic alignment axioms or human-approved mappings.']
    return result


def review(root, output, method):
    from dotenv import dotenv_values
    from .backend import ModelClient
    from .schema_workflow import request, digest, export_owl
    root, output = Path(root), Path(output)
    records = json.loads((output / 'retrieval_comparison.json').read_text(encoding='utf-8'))
    env = dotenv_values(root / '.env')
    client = ModelClient(env)
    decisions = []
    try:
        for start in range(0, len(records), 4):
            packet = review_packet(records[start:start+4], method)
            value = {'concepts': packet}
            config = [env.get('OPENAI_MODEL'), env.get('OPENAI_BASE_URL'), client.protocol]
            key = digest([PROMPT, value, config])
            record = request(client, PROMPT, value, lambda v: validate_decisions(v, packet), output / 'cache' / (key + '.json'))
            decisions.extend(validate_decisions(record['response'], packet))
            print(method + ': reviewed ' + str(len(decisions)), flush=True)
    finally:
        client.close()
    write(output / method / 'decisions.json', {'review_origin': 'model_not_human',
                                              'model': env.get('OPENAI_MODEL'),
                                              'prompt_sha256': hashlib.sha256(PROMPT.encode()).hexdigest(),
                                              'retrieval_sha256': sha(output / 'retrieval_comparison.json'),
                                              'decisions': decisions})
    schema = json.loads((root / 'outputs/six_arm_35_15/run/train/schema.json').read_text(encoding='utf-8'))
    candidate = apply_proposals(schema, decisions)
    write(output / method / 'schema.json', candidate)
    graph = export_owl(candidate, output / method / 'task.owl')
    return {'method': method, 'decisions': dict(Counter(d['decision'] for d in decisions)), 'owl_triples': len(graph)}


def evaluate_reference(records, reference, decisions=None):
    lookup = {r['concept_id']: r for r in records}
    if len({r['concept_id'] for r in reference['items']}) != len(reference['items']):
        raise ValueError('Duplicate reference concept')
    for r in reference['items']:
        if r['concept_id'] not in lookup:
            raise ValueError('Unknown reference concept')
        if r['annotation_status'] == 'human_verified':
            if not r.get('annotator') or not r.get('rationale', '').strip():
                raise ValueError('Human reference requires annotator and rationale')
            if r['reference_status'] not in {'match_available', 'no_suitable_mapping', 'uncertain'}:
                raise ValueError('Invalid human reference status')
            if r['reference_status'] == 'match_available' and any(
                not set(r.get('expected_relations', {}).get(iri, [])) <= RELATIONS
                or not r.get('expected_relations', {}).get(iri) for iri in r['expected_iris']
            ):
                raise ValueError('Positive reference requires valid acceptable relations per IRI')
    groups = {}
    for split in ('development', 'evaluation', 'all'):
        eligible = [r for r in reference['items'] if r['annotation_status'] == 'human_verified'
                    and (split == 'all' or lookup[r['concept_id']]['split'] == split)]
        known = [r for r in eligible if r['reference_status'] == 'match_available']
        negatives = [r for r in eligible if r['reference_status'] == 'no_suitable_mapping']
        if any(not r['expected_iris'] for r in known):
            raise ValueError('Verified positive requires expected IRIs')
        if any(r['expected_iris'] for r in negatives):
            raise ValueError('Verified no-match cannot have expected IRIs')
        scores = {}
        for method in METHODS:
            ranks = []
            for r in known:
                candidates = lookup[r['concept_id']]['methods'][method]
                ranks.append(next((i+1 for i, c in enumerate(candidates) if c['iri'] in r['expected_iris']), None))
            scores[method] = {'recall_at_5': sum(x is not None and x <= 5 for x in ranks) / len(known) if known else None,
                              'recall_at_10': (sum(x is not None and x <= 10 for x in ranks) / len(known)) if known and method != 'lexical' else None}
            if decisions and method in decisions:
                chosen = {d['concept_id']: d for d in decisions[method]}
                accepted = [r for r in known + negatives if chosen[r['concept_id']]['decision'] == 'select_reference']
                def correct(r):
                    d = chosen[r['concept_id']]
                    return d['selected_iri'] in r['expected_iris'] and d['mapping_relation'] in r.get('expected_relations', {}).get(d['selected_iri'], [])
                correct_count = sum(correct(r) for r in accepted)
                scores[method].update({'mapping_precision': correct_count / len(accepted) if accepted else None,
                                      'mapping_recall': correct_count / len(known) if known else None,
                                      'false_accept_rate': sum(chosen[r['concept_id']]['decision'] == 'select_reference' for r in negatives) / len(negatives) if negatives else None})
        groups[split] = {'human_verified': len(eligible), 'positive_cases': len(known), 'no_match_cases': len(negatives), 'methods': scores}
    return groups


def summarize(output):
    output = Path(output)
    records = json.loads((output / 'retrieval_comparison.json').read_text(encoding='utf-8'))
    reference = json.loads((output / 'reference_annotations.json').read_text(encoding='utf-8'))
    manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
    if reference['index_sha256'] != manifest['input_hashes']['outputs/fibo_index_complete.json']:
        raise ValueError('Reference index hash mismatch')
    decisions, summaries = {}, {}
    for method in METHODS:
        path = output / method / 'decisions.json'
        artifact = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
        if artifact and (artifact.get('retrieval_sha256') != sha(output / 'retrieval_comparison.json')
                         or artifact.get('prompt_sha256') != hashlib.sha256(PROMPT.encode()).hexdigest()):
            raise ValueError('Review artifact is stale; rerun review stage with current retrieval and prompt')
        values = artifact['decisions'] if artifact else []
        if values:
            validate_decisions({'decisions': values}, review_packet(records, method))
            decisions[method] = values
        summaries[method] = {'concepts_with_candidates': sum(bool(r['methods'][method]) for r in records),
                             'model_decisions': dict(Counter(d['decision'] for d in values)),
                             'proposed_relations': dict(Counter(d['mapping_relation'] for d in values if d['selected_iri'])),
                             'selected_namespaces': dict(Counter('FIBO' if '/fibo/ontology/' in d['selected_iri']
                                                                 else 'Commons' if '/spec/Commons/' in d['selected_iri']
                                                                 else 'other' for d in values if d['selected_iri'])),
                             'quality_claim': 'Counts are not accuracy; independent human reference required.'}
    report = {'concept_count': len(records), 'methods': summaries,
              'all_reviews_complete': all(len(decisions.get(m, [])) == len(records) for m in METHODS),
              'quality_metrics': evaluate_reference(records, reference, decisions),
              'limitations': manifest['limitations']}
    write(output / 'quality_report.json', report)
    def safe(value):
        return str(value).replace('|', '/').replace('\n', ' ')
    lines = ['# FIBO 真实训练概念检索与 Schema 审核', '',
             '共 '+str(len(records))+' 个概念。以下是模型审核提议，不是人工确认的准确率。', '',
             '| 方案 | 有候选的概念 | 模型选择引用 | 模型拒绝候选 | 模型不确定 |',
             '|---|---:|---:|---:|---:|']
    for m in METHODS:
        counts = summaries[m]['model_decisions']
        lines.append('| '+m+' | '+str(summaries[m]['concepts_with_candidates'])+' | '+str(counts.get('select_reference', 0))+' | '+str(counts.get('no_suitable_candidate', 0))+' | '+str(counts.get('uncertain', 0))+' |')
    lines += ['', '原字符串方案最多返回 5 个；dense/RRF 返回 10 个。Recall@5 才能在相同输出数量下比较。',
              'dense 与 RRF 使用相同 embedding 查询和类过滤；原字符串方案只使用名称且没有类过滤。',
              '三个 Schema 只新增外部引用注释，未自动新增类、关系、等价或子类公理。',
              '参考标注未确认前，EM/F1 和本体映射准确率不在本报告中声称。', '',
              '## 逐项检查', '', '| 名称 | 字符串首位 | embedding 首位 | RRF 首位 | RRF 模型选择及理由 |',
              '|---|---|---|---|---|']
    rrf = {d['concept_id']: d for d in decisions.get('rrf', [])}
    for r in records:
        tops = ['; '.join(r['methods'][m][0]['labels']) if r['methods'][m] else '无候选' for m in METHODS]
        decision = rrf.get(r['concept_id'], {})
        selected = next((c for c in r['methods']['rrf'] if c['iri'] == decision.get('selected_iri')), None)
        reason = ('; '.join(selected['labels']) if selected else decision.get('decision', '待审核')) + '；' + decision.get('rationale', '')
        lines.append('| '+' | '.join(safe(v) for v in [r['label'], *tops, reason])+' |')
    (output / 'report_zh.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    return report
