"""Post-hoc candidate review of learned schema. Never changes trained artifacts."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
from typing import Literal

import numpy as np
from dotenv import dotenv_values
from pydantic import Field

from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.multikind_retrieval import MultiKindRetriever, KINDS
from fibo_hybridqa.sequential_schema import Strict, invoke, save, digest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT/'outputs/sequential_schema_35_v1/schema_final.json'
INDEX = ROOT/'outputs/fibo_index_complete.json'
PROMPT = ROOT/'prompts/sequential_schema/fibo_review.md'
KIND = {'classes': 'class', 'object_properties': 'object_property', 'data_properties': 'data_property'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def namespace(iri):
    return 'FIBO' if '/fibo/ontology/' in iri else 'Commons' if '/spec/Commons/' in iri else 'other_import'


class Decision(Strict):
    schema_id: str
    decision: Literal['select_reference', 'no_suitable_candidate', 'uncertain']
    selected_iri: str | None
    mapping_relation: Literal['exact_reference', 'broader_reference', 'related_reference', 'requires_remodeling'] | None
    confidence: Literal['high', 'medium', 'low']
    reason: str
    source_evidence_ids: list[str] = Field(min_length=1)
    local_schema_issue: str | None = None


class Decisions(Strict):
    decisions: list[Decision]


def query_item(element, kind, classes):
    description = 'Definition: '+element['description']+'. Modeling kind: '+kind+'. '
    if kind == 'class':
        description += 'Parents: '+'; '.join(classes[p]['label'] for p in element.get('parents', []))
    else:
        description += 'Domain: '+classes[element['domain']]['label']+'. '
        description += 'Range: '+(classes[element['range']]['label'] if kind == 'object_property' else element['datatype'])
    # This is query construction text, not fabricated source evidence. The real
    # original evidence is preserved separately in the candidate artifact.
    return {'label': element['label'], 'semantic_role': 'schema_element', 'evidence': [{'quote': description}]}


def shortlist(primary, alternative):
    ids, selected = set(), []
    for mode in ('rrf', 'dense'):
        for c in primary[mode][:5]:
            if c['iri'] not in ids:
                ids.add(c['iri']); selected.append(c)
    alternate_count = 0
    for mode in ('dense', 'rrf'):
        for c in alternative[mode][:3]:
            if c['iri'] not in ids and alternate_count < 4:
                ids.add(c['iri']); selected.append(c); alternate_count += 1
    return selected


def prepare(output):
    schema, index = read(SCHEMA), read(INDEX)
    classes = {c['id']: c for c in schema['classes']}
    retriever = MultiKindRetriever(INDEX, ROOT/'outputs/hybrid_vectors', ROOT/'data/models')
    rows, vectors, queries = [], [], []
    for group, kind in KIND.items():
        for element in schema[group]:
            item = query_item(element, kind, classes)
            query, vector, scores = retriever.score(item)
            primary = retriever.ranked(scores, [kind])
            alternate = retriever.ranked(scores, [k for k in KINDS if k != kind])
            rows.append({'schema_id': element['id'], 'kind': kind, 'element': element,
                         'local_endpoints': {key: classes[element[key]] for key in ('domain','range') if element.get(key) in classes},
                         'primary': primary, 'alternative_kinds': alternate,
                         'review_candidates': shortlist(primary, alternate)})
            queries.append({'row': len(rows)-1, 'schema_id': element['id'], 'query_text': query})
            vectors.append(vector)
    output.mkdir(parents=True, exist_ok=True)
    save(output/'candidates.json', rows)
    save(output/'queries.json', queries)
    np.save(output/'query_vectors.npy', np.asarray(vectors, dtype=np.float32), allow_pickle=False)
    save(output/'manifest.json', {'schema_sha256': digest(schema), 'fibo_index_sha256': digest(index),
                                 'schema_elements': len(rows), 'counts_by_kind': dict(Counter(r['kind'] for r in rows)),
                                 'query_format': 'label + definition + modeling kind + domain/range/parent labels; no whole paragraph stuffing',
                                 'primary_scope': 'same kind', 'alternative_scope': 'other two kinds; requires remodeling',
                                 'review_budget': 'top5RRF union top5dense plus at most4 other-kind candidates per element',
                                 'rrf_channels': ['bm25','dense','name'], 'rank_constant': 60, 'channel_window': 50,
                                 'query_shape': list(np.asarray(vectors).shape), 'ontology_modified': False})
    print('Prepared '+str(len(rows))+' schema elements.', flush=True)


def packet(rows, terms):
    def endpoint_labels(iris):
        return [{'iri': iri, 'labels': terms.get(iri, {}).get('labels', [])} for iri in iris[:5]]
    result = []
    for row in rows:
        cs = []
        for c in row['review_candidates']:
            cs.append({k: c.get(k, []) for k in ('iri','labels','definitions','kinds')})
            cs[-1].update({'parents': endpoint_labels(c.get('parents', [])),
                           'domains': endpoint_labels(c.get('domains', [])),
                           'ranges': endpoint_labels(c.get('ranges', [])), 'namespace': namespace(c['iri'])})
        result.append({'schema_id': row['schema_id'], 'kind': row['kind'], 'element': row['element'],
                       'local_endpoints': row['local_endpoints'], 'candidates': sorted(cs, key=lambda c:c['iri'])})
    return result


def validate(value, items):
    lookup, seen = {x['schema_id']:x for x in items}, set()
    for decision in value['decisions']:
        key = decision['schema_id']
        if key not in lookup or key in seen:
            raise ValueError('Unknown/duplicate schema ID')
        seen.add(key)
        source_ids = {e['source_id'] for e in lookup[key]['element']['evidence']}
        if not set(decision['source_evidence_ids']) <= source_ids or not decision['reason'].strip():
            raise ValueError('Invalid source evidence/reason')
        if decision['decision'] == 'select_reference':
            candidates = {c['iri']:c for c in lookup[key]['candidates']}
            if decision['selected_iri'] not in candidates or decision['mapping_relation'] is None:
                raise ValueError('Selected IRI must be offered with a relation')
            kinds = candidates[decision['selected_iri']]['kinds']
            if lookup[key]['kind'] not in kinds and decision['mapping_relation'] != 'requires_remodeling':
                raise ValueError('Cross-kind reference requires remodeling, never direct equivalence')
        elif decision['selected_iri'] is not None or decision['mapping_relation'] is not None:
            raise ValueError('Nonselection cannot assert a mapping')
    if seen != set(lookup):
        raise ValueError('Missing decisions')
    return value['decisions']


def review_batch(output, rows, terms):
    items = packet(rows, terms)
    client = ModelClient(dotenv_values(ROOT/'.env'))
    try:
        values, key = invoke(client, PROMPT.read_text(encoding='utf-8'), {'items':items}, Decisions,
                             lambda v: validate(v, items), output/'cache')
    finally:
        client.close()
    return values, key


def review(output):
    rows = read(output/'candidates.json')
    terms = {t['iri']:t for t in read(INDEX)['terms']}
    decisions, keys = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(review_batch, output, rows[i:i+4], terms) for i in range(0, len(rows), 4)]
        for future in as_completed(jobs):
            try:
                result, key = future.result()
            except Exception as exc:
                for job in jobs: job.cancel()
                status = getattr(getattr(exc, 'response', None), 'status_code', None)
                save(output/'automatic_review_status.json', {'status':'stopped', 'error_type':type(exc).__name__,
                     'http_status':status, 'completed_reviews':len(decisions), 'ontology_modified':False})
                raise
            decisions.extend(result); keys.append(key)
            print('Reviewed '+str(len(decisions))+'/'+str(len(rows)), flush=True)
    order = {row['schema_id']: i for i,row in enumerate(rows)}
    decisions.sort(key=lambda d:order[d['schema_id']])
    save(output/'decisions.json', {'review_origin':'model_proposals_not_human_gold', 'schema_sha256':digest(read(SCHEMA)),
                                   'candidates_sha256':digest(rows), 'prompt_sha256':digest(PROMPT.read_text(encoding='utf-8')),
                                   'decisions':decisions, 'request_keys':keys})


def report(output):
    rows, artifact = read(output/'candidates.json'), read(output/'decisions.json')
    terms = {t['iri']:t for t in read(INDEX)['terms']}
    if artifact['schema_sha256'] != digest(read(SCHEMA)) or artifact['candidates_sha256'] != digest(rows):
        raise ValueError('Schema/candidates changed after review')
    decisions = validate(artifact, packet(rows, terms))
    lookup, matches = {x['schema_id']:x for x in rows}, []
    for d in decisions:
        if d['selected_iri']:
            term = terms[d['selected_iri']]
            matches.append({**d, 'local_kind':lookup[d['schema_id']]['kind'],
                            'local_label':lookup[d['schema_id']]['element']['label'],
                            'target_labels':term['labels'], 'target_definitions':term['definitions'],
                            'namespace':namespace(term['iri'])})
    summary = {'elements':len(rows), 'decisions':dict(Counter(d['decision'] for d in decisions)),
               'relations':dict(Counter(x['mapping_relation'] for x in matches)),
               'namespaces':dict(Counter(x['namespace'] for x in matches)), 'matches':matches,
               'ontology_unchanged':digest(read(SCHEMA)) == artifact['schema_sha256'],
               'limitations':['Model proposals, not approved logical mappings. No precision/gold claim.',
                              'No suitable candidate means only the offered shortlist was rejected.',
                              'Same-kind matching still needs domain/range and role checks; cross-kind requires ontology redesign.']}
    save(output/'summary.json', summary)
    lines = ['# 新生成本体的FIBO候选复核', '', '检索全部232个类/对象属性/数据属性；以下均为待核对建议，未修改原本体。', '',
             '模型决策：'+json.dumps(summary['decisions'],ensure_ascii=False),
             '建议关系：'+json.dumps(summary['relations'],ensure_ascii=False),
             '来源：'+json.dumps(summary['namespaces'],ensure_ascii=False), '',
             '| 本地元素 | 类型 | 外部候选 | 来源 | 建议关系 | 理由 |', '|---|---|---|---|---|---|']
    for m in matches:
        values = [m['local_label'],m['local_kind'],'['+'; '.join(m['target_labels'])+']('+m['selected_iri']+')',
                  m['namespace'],m['mapping_relation'],m['reason']]
        lines.append('| '+' | '.join(v.replace('|','/').replace('\n',' ') for v in values)+' |')
    lines += ['', '原本体仍保留；候选同名不代表等价，broader_reference表示只能作为更宽概念参考，requires_remodeling表示必须先调整建模。',
              'Commons是FIBO导入的基础本体，不能全部算作FIBO自身的概念。']
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print({k:v for k,v in summary.items() if k not in {'matches','limitations'}},flush=True)


def offline_report(output):
    rows, manual = read(output/'candidates.json'), read(output/'manual_review.json')
    if manual['schema_sha256'] != digest(read(SCHEMA)):
        raise ValueError('Manual review refers to another schema')
    summary = {'schema_elements_retrieved':len(rows), 'focused_elements_checked':len(manual['items']),
               'remaining_elements_not_adjudicated':len(rows)-len(manual['items']),
               'focused_verdicts':dict(Counter(x['verdict'] for x in manual['items'])),
               'automatic_review_status':read(output/'automatic_review_status.json'),
               'ontology_unchanged':digest(read(SCHEMA)) == read(output/'manifest.json')['schema_sha256'],
               'review_scope':'Focused assistant inspection of local source/definitions, not independent human gold or all232 adjudication.'}
    save(output/'offline_summary.json',summary)
    lines=['# 新本体的FIBO重点候选核对', '',
           '已检索全部232项（94类、81对象属性、57数据属性）。API返回402计费错误，自动批量审核未完成。',
           '以下为基于本地定义的重点核对，不冒充人工金标，也不代表全部232项已审核。原本体没有修改。', '',
           '| 本地元素 | 外部候选 | 来源 | 使用建议 | 核对说明 |', '|---|---|---|---|---|']
    for item in manual['items']:
        for t in item['targets']:
            values=[item['schema_id'],'['+'; '.join(t['labels'])+']('+t['iri']+')',namespace(t['iri']),
                    item['suggested_relation'] or item['verdict'],item['reason']]
            lines.append('| '+' | '.join(v.replace('|','/').replace('\n',' ') for v in values)+' |')
    lines += ['', 'broader_reference是上位参考，related_reference是相关参考；requires_remodeling表示需要先调整实体/属性结构，不能直接等价映射。',
              'targets中的discovery说明来自初始检索列表还是扩大本地索引核对；未在前10中找到的参考不会伪装成原始召回结果。',
              '后续应先审阅这些建议，再决定是否改Schema或引入FIBO公理。']
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(summary,flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--stage',choices=['prepare','review','report','offline_report','all'],default='all')
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/learned_schema_fibo_candidates_v1')
    args=parser.parse_args()
    if args.stage in {'prepare','all'}: prepare(args.output)
    if args.stage in {'review','all'}: review(args.output)
    if args.stage in {'report','all'}: report(args.output)
    if args.stage == 'offline_report': offline_report(args.output)
