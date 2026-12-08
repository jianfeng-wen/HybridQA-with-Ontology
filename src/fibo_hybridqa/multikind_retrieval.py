"""Paired class-only/all-kind retrieval, with frozen queries and saved vectors."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import numpy as np
from rapidfuzz.fuzz import WRatio

from .hybrid_retrieval import HybridRetriever, MODEL, normalize, route
from .ontology_retrieval_quality import sha, write, review_packet, apply_proposals, PROMPT as CLASS_PROMPT

KINDS = ('class', 'object_property', 'data_property')
ARMS = ('dense_class', 'rrf_class', 'dense_all', 'rrf_all')
RELATIONS = {'exact_reference', 'broader_reference', 'related_reference', 'type_assignment', 'property_reference'}
PROMPT = CLASS_PROMPT.replace(
    "This run ONLY accepts class references: selected candidate MUST have 'class' in kinds. NEVER select an object_property/data_property,\n"
    "even as related_reference. Some legacy shortlists contain only properties: reject those shortlists, do not select a property.",
    "Candidates may be class, object_property or data_property. Inspect kinds and domain/range; never treat a property as a class."
).replace(
    'For selection relation must be one of the four above.',
    'For a selected class relation must be one of the four above. For a selected property, relation MUST be property_reference.'
) + """
For every decision also return property_usage: null for class/nonselection; a short Chinese explanation for property selection.
property_reference means a potential schema predicate reference, NOT equivalence of the noun phrase to that property.
An object_property relates two resources; data_property relates a resource to a literal. Only select a property when source evidence
supports its concrete relationship/attribute and its domain/range is compatible. State the intended subject/object or subject/value
roles in property_usage. A generic 'has value' or 'is provided by' is not a match just because any number has a value or is provided.
The same fixed source concepts are reviewed under both candidate scopes; do not force noun/metric inputs to become relationships.
Property proposals are exploratory annotations; no executable binding or OWL property assertions are generated here.
Required JSON example for nonselection:
{"concept_id":"...","decision":"no_suitable_candidate","selected_iri":null,"mapping_relation":null,
 "property_usage":null,"rationale":"中文理由","source_evidence_ids":["..."]}
For no_suitable_candidate or uncertain, selected_iri, mapping_relation AND property_usage MUST all be JSON null.
Put explanations of rejected property uses ONLY in rationale, never in property_usage. Never use the string "null".
"""


class MultiKindRetriever(HybridRetriever):
    def score(self, item):
        routing = route({**item, 'target_kind': 'class'})
        context = ' '.join(e['quote'] for e in item.get('evidence', []))[:900]
        query = item['label'] + '. ' + context + '. ' + ' '.join(routing['query_hints'])
        vector = np.asarray(next(self.embedder.query_embed(query)), dtype=np.float32)
        if vector.shape != (self.matrix.shape[1],) or not np.isfinite(vector).all():
            raise ValueError('Invalid query vector')
        norm = float(np.linalg.norm(vector))
        if norm < 1e-12:
            raise ValueError('Zero query vector')
        vector /= norm
        dense = self.matrix @ vector
        bm25 = np.zeros(len(self.terms))
        names = np.zeros(len(self.terms))
        for variant in [item['label']] + routing['query_hints']:
            words = set(normalize(variant))
            for i, term in enumerate(self.terms):
                if not set(term['kinds']) & set(KINDS):
                    continue
                score = 0
                for word in words:
                    tf = self.counts[i][word]
                    if tf:
                        score += self.idf.get(word, 0) * tf * 2.5 / (tf + 1.5 * (1-.75+.75*self.lengths[i]/self.avg))
                bm25[i] = max(bm25[i], score)
                names[i] = max(names[i], max((WRatio(' '.join(normalize(variant)), ' '.join(normalize(t)))
                                             for t in term['labels']), default=0))
        return query, vector, {'dense': dense, 'bm25': bm25, 'name': names}

    def ranked(self, scores, kinds, limit=10):
        if not kinds or not set(kinds) <= set(KINDS):
            raise ValueError('Unsupported search scope')
        allowed = [i for i, t in enumerate(self.terms) if set(t['kinds']) & set(kinds)]
        order = lambda channel, indices: sorted(indices, key=lambda i: (-float(scores[channel][i]), self.terms[i]['iri']))
        dense_order = order('dense', allowed)
        channels = {'dense': dense_order[:50],
                    'bm25': order('bm25', [i for i in allowed if scores['bm25'][i] > 0])[:50],
                    'name': order('name', [i for i in allowed if scores['name'][i] >= 65])[:50]}
        ranks = {}
        for channel, values in channels.items():
            for rank, i in enumerate(values, 1):
                ranks.setdefault(i, {})[channel] = rank
        fused = {i: sum(1/(60+r) for r in values.values()) for i, values in ranks.items()}
        fused_order = sorted(fused, key=lambda i: (-fused[i], self.terms[i]['iri']))
        def candidate(i):
            return {**self.terms[i], 'dense_cosine': float(scores['dense'][i]),
                    'bm25_score': float(scores['bm25'][i]), 'name_score': float(scores['name'][i]),
                    'rrf_score': fused.get(i, 0), 'channel_ranks': ranks.get(i, {})}
        return {'dense': [candidate(i) for i in dense_order[:limit]],
                'rrf': [candidate(i) for i in fused_order[:limit]]}


def prepare(root, output):
    root, output = Path(root), Path(output)
    original = root / 'outputs/ontology_retrieval_quality_v1/retrieval_comparison.json'
    index = root / 'outputs/fibo_index_complete.json'
    records = json.loads(original.read_text(encoding='utf-8'))
    retriever = MultiKindRetriever(index, root/'outputs/hybrid_vectors', root/'data/models')
    results, vectors, queries = [], [], []
    for row, record in enumerate(records):
        item = {k: deepcopy(record[k]) for k in ('concept_id', 'context_id', 'label', 'semantic_role', 'evidence', 'split')}
        query, vector, scores = retriever.score(item)
        single = retriever.ranked(scores, ['class'])
        mixed = retriever.ranked(scores, KINDS)
        by_kind = {kind: retriever.ranked(scores, [kind]) for kind in KINDS}
        methods = {'dense_class': single['dense'], 'rrf_class': single['rrf'],
                   'dense_all': mixed['dense'], 'rrf_all': mixed['rrf']}
        # Compare retrieval, before review, with the previous run. Tiny CPU
        # floating differences are tolerated only in values, not top10 IRIs.
        replay = {method: [c['iri'] for c in single[method]] == [c['iri'] for c in record['methods'][method]]
                  for method in ('dense', 'rrf')}
        results.append({**item, 'methods': methods, 'by_kind': by_kind, 'class_replay_matches_v1': replay})
        vectors.append(vector)
        queries.append({'row': row, 'concept_id': item['concept_id'], 'context_id': item['context_id'], 'query_text': query})
    output.mkdir(parents=True, exist_ok=True)
    np.save(output/'query_vectors.npy', np.asarray(vectors, dtype=np.float32), allow_pickle=False)
    write(output/'queries.json', queries)
    write(output/'retrieval_comparison.json', results)
    manifest = {'version': 'multikind-v1', 'model': MODEL, 'concept_count': len(results),
                'term_count_by_kind': dict(Counter(k for t in retriever.terms for k in t['kinds'])),
                'allowed_kinds': list(KINDS), 'arms': list(ARMS), 'top_k': 10,
                'rrf_channels': ['bm25', 'dense', 'name'], 'rrf_constant': 60, 'channel_window': 50,
                'query_policy': 'Exactly previous v1 label + first900 evidence chars + role hints; shared by all scopes.',
                'input_hashes': {p.relative_to(root).as_posix(): sha(p) for p in
                                 (original, index, root/'outputs/hybrid_vectors/vectors.npy',
                                  root/'outputs/six_arm_35_15/run/train/schema.json')},
                'query_shape': list(np.asarray(vectors).shape), 'query_vectors_sha256': sha(output/'query_vectors.npy'),
                'queries_sha256': sha(output/'queries.json'), 'implementation_sha256': sha(__file__),
                'class_replay_matching_counts': {m: sum(r['class_replay_matches_v1'][m] for r in results) for m in ('dense', 'rrf')},
                'limitations': ['Model proposals, not independently verified mappings or precision.',
                                'Original59 inputs are noun/metric/unit mentions, not an independently extracted relation dataset.',
                                'Mixed global top10 can crowd out useful class candidates; per-kind top10 saved separately.',
                                'Property references are annotations only; no new executable predicate bindings or logical axioms.']}
    write(output/'manifest.json', manifest)
    return manifest


def validate(value, packet):
    lookup = {x['concept_id']: x for x in packet}
    if not isinstance(value.get('decisions'), list):
        raise ValueError('decisions list required')
    seen = set()
    for d in value['decisions']:
        key = d['concept_id']
        if key in seen or key not in lookup:
            raise ValueError('Duplicate or unknown concept')
        seen.add(key)
        if not isinstance(d.get('rationale'), str) or not d['rationale'].strip():
            raise ValueError('Rationale required')
        evidence = {e.get('source', e.get('source_id')) for e in lookup[key]['evidence']}
        if not d.get('source_evidence_ids') or not set(d['source_evidence_ids']) <= evidence:
            raise ValueError('Invalid evidence')
        if d['decision'] == 'select_reference':
            candidates = {c['iri']: c for c in lookup[key]['candidates']}
            if d['selected_iri'] not in candidates or d.get('mapping_relation') not in RELATIONS:
                raise ValueError('Unknown IRI or mapping relation')
            kinds = candidates[d['selected_iri']]['kinds']
            if d['mapping_relation'] == 'property_reference':
                if not set(kinds) & {'object_property', 'data_property'} or not isinstance(d.get('property_usage'), str) or not d['property_usage'].strip():
                    raise ValueError('Property reference requires property candidate and concrete usage')
            else:
                if 'class' not in kinds or d.get('property_usage') is not None:
                    raise ValueError('Class relation requires class candidate and null property_usage')
                if d['mapping_relation'] == 'type_assignment' and lookup[key]['semantic_role'] != 'subject':
                    raise ValueError('Only subject permits type_assignment')
        elif d['decision'] in {'no_suitable_candidate', 'uncertain'}:
            if any(d.get(k) is not None for k in ('selected_iri', 'mapping_relation', 'property_usage')):
                raise ValueError('Nonselection cannot carry mapping')
        else:
            raise ValueError('Unknown decision')
    if seen != set(lookup):
        raise ValueError('Missing decisions')
    return value['decisions']


def review(root, output, arm):
    from dotenv import dotenv_values
    from .backend import ModelClient
    from .schema_workflow import request, digest, export_owl
    root, output = Path(root), Path(output)
    records = json.loads((output/'retrieval_comparison.json').read_text(encoding='utf-8'))
    env = dotenv_values(root/'.env')
    client = ModelClient(env)
    decisions = []
    try:
        for start in range(0, len(records), 4):
            packet = review_packet(records[start:start+4], arm)
            value = {'concepts': packet}
            config = [env.get('OPENAI_MODEL'), env.get('OPENAI_BASE_URL'), client.protocol,
                      env.get('LLM_MAX_TOKENS'), env.get('LLM_THINKING')]
            key = digest([PROMPT, value, config])
            response = request(client, PROMPT, value, lambda v: validate(v, packet), output/'cache'/(key+'.json'))
            decisions.extend(validate(response['response'], packet))
            print(arm+': '+str(len(decisions)), flush=True)
    finally:
        client.close()
    write(output/arm/'decisions.json', {'review_origin': 'model_not_human', 'model': env.get('OPENAI_MODEL'),
                                       'prompt_sha256': hashlib.sha256(PROMPT.encode()).hexdigest(),
                                       'retrieval_sha256': sha(output/'retrieval_comparison.json'), 'decisions': decisions})
    base = json.loads((root/'outputs/six_arm_35_15/run/train/schema.json').read_text(encoding='utf-8'))
    schema = apply_proposals(base, decisions)
    choices = {d['concept_id']: d for d in decisions}
    for v in schema['vocabulary']:
        v['alignment']['property_usage'] = choices[v['id']].get('property_usage')
        selected = next((c for r in records if r['concept_id'] == v['id'] for c in r['methods'][arm]
                         if c['iri'] == v['external_reference']), None)
        v['alignment']['selected_kinds'] = selected['kinds'] if selected else []
    write(output/arm/'schema.json', schema)
    export_owl(schema, output/arm/'task.owl')
    return dict(Counter(d['decision'] for d in decisions))


def summarize(output):
    output = Path(output)
    records = json.loads((output/'retrieval_comparison.json').read_text(encoding='utf-8'))
    summaries, chosen = {}, {}
    for arm in ARMS:
        artifact = json.loads((output/arm/'decisions.json').read_text(encoding='utf-8'))
        if artifact['retrieval_sha256'] != sha(output/'retrieval_comparison.json') or artifact['prompt_sha256'] != hashlib.sha256(PROMPT.encode()).hexdigest():
            raise ValueError('Stale review')
        decisions = validate(artifact, review_packet(records, arm))
        chosen[arm] = {d['concept_id']: d for d in decisions}
        selections = []
        for r in records:
            d = chosen[arm][r['concept_id']]
            if d['selected_iri']:
                term = next(c for c in r['methods'][arm] if c['iri'] == d['selected_iri'])
                selections.append({'concept_id': r['concept_id'], 'label': r['label'], 'selected_iri': term['iri'],
                                   'selected_labels': term['labels'], 'selected_kinds': term['kinds'], **d})
        summaries[arm] = {'decisions': dict(Counter(d['decision'] for d in decisions)),
                          'top10_type_counts': dict(Counter(k for r in records for c in r['methods'][arm] for k in c['kinds'])),
                          'concepts_with_property_candidate': sum(any(set(c['kinds']) & {'object_property', 'data_property'} for c in r['methods'][arm]) for r in records),
                          'selected_type_counts': dict(Counter(k for s in selections for k in s['selected_kinds'])),
                          'selections': selections}
    changes = []
    for r in records:
        for method in ('dense', 'rrf'):
            old, new = chosen[method+'_class'][r['concept_id']], chosen[method+'_all'][r['concept_id']]
            if (old['selected_iri'], old['decision'], old['mapping_relation']) != (new['selected_iri'], new['decision'], new['mapping_relation']):
                changes.append({'concept_id': r['concept_id'], 'label': r['label'], 'method': method,
                                'class_only': old, 'all_kinds': new})
    report = {'concept_count': len(records), 'arms': summaries, 'changed_decisions': changes,
              'accuracy': None, 'accuracy_reason': 'No independent human reference; acceptance counts are not correctness.',
              'property_dataset_limit': 'Existing59 inputs are concept mentions, not full relation/attribute slots.'}
    audit_path = output/'engineering_audit.json'
    audit = json.loads(audit_path.read_text(encoding='utf-8')) if audit_path.exists() else None
    report['engineering_audit_file'] = audit_path.name if audit else None
    write(output/'comparison_report.json', report)
    lines = ['# 三种本体类型的检索对比', '', '同一59个概念、相同查询向量、相同审核提示词。结果是模型提议，不是准确率。', '',
             '| 方案 | 类候选数 | 对象属性候选数 | 数据属性候选数 | 选择引用 | 拒绝 | 不确定 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|']
    for arm, s in summaries.items():
        counts, d = s['top10_type_counts'], s['decisions']
        lines.append('| '+' | '.join(map(str, [arm, counts.get('class', 0), counts.get('object_property', 0), counts.get('data_property', 0),
                                                d.get('select_reference', 0), d.get('no_suitable_candidate', 0), d.get('uncertain', 0)]))+' |')
    lines += ['', 'class为只检索类；all为类、对象属性、数据属性在同一个候选池竞争前10名。',
              '每类分别取前10的候选也保存于 retrieval_comparison.json 的 by_kind，未对这些额外列表另做模型审核。',
              '本轮重跑只检索类的对照，因为审核提示词现在允许属性；不能直接把变化全部归因于放开类型。', '',
              '## 模型提出的引用', '']
    for arm, s in summaries.items():
        lines += ['### '+arm, '']
        for selection in s['selections']:
            text = selection['label']+' → '+', '.join(selection['selected_labels'])+'；'+selection['mapping_relation']+'；'+selection['rationale']
            if selection.get('property_usage'):
                text += '；属性用法：'+selection['property_usage']
            lines.append('- '+text.replace('\n', ' '))
        if not s['selections']:
            lines.append('模型未提出引用。')
        lines.append('')
    if audit:
        lines += ['## 针对属性提议的工程核对', '',
                  '以下是基于原文和定义的针对性检查，不是独立人工金标。保留模型原提议以便对照，不将它们自动用于构图。', '']
        for item in audit['items']:
            lines.append('- '+item['label']+' → '+', '.join(item['selected_labels'])+'：'+item['reason'])
        lines += ['', '本轮不支持直接认为放开类型提高了准确率。建议下一轮先区分类、关系、值字段，再按定义域/值域和期间口径审核，避免所有名词都与所有属性混排。', '']
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    return report
