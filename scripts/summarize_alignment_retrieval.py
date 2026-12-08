"""Audit saved multiview retrieval and compare candidates, without API calls."""
from collections import Counter
import json
from pathlib import Path
import numpy as np
from fibo_hybridqa.alignment_workbench import ROOT,read,save,sha


def run():
    output=ROOT/'outputs/alignment_workbench_v1'
    manifest=read(output/'retrieval_manifest.json');rows=read(output/'candidates.json')
    old=read(ROOT/'outputs/v4_fibo_embedding_bm25/candidates.json')
    previous_review=read(ROOT/'outputs/v4_fibo_embedding_bm25/review.json')
    old_by_id={r['schema_id']:r for r in old}
    if set(old_by_id)!={r['schema_id'] for r in rows}:raise ValueError('Different local elements')
    if manifest['candidates_sha256']!=sha(output/'candidates.json'):raise ValueError('Candidate hash mismatch')
    source=np.load(output/'source_view_vectors.npy',allow_pickle=False)
    target=np.load(output/'target_views/vectors.npy',allow_pickle=False)
    scores=np.load(output/'scores.npz',allow_pickle=False)
    for matrix in (source,target):
        if not np.isfinite(matrix).all() or not np.allclose(np.linalg.norm(matrix,axis=1),1,atol=1e-5):raise ValueError('Vector validation failed')
    if source.shape[0]!=manifest['source_views'] or target.shape[0]!=manifest['target_views']:raise ValueError('View count mismatch')
    if scores['dense'].shape!=scores['bm25'].shape or scores['dense'].shape!=(len(rows),manifest['target_terms']):raise ValueError('Score shape mismatch')
    for key,expected in manifest['signature']['inputs'].items():
        if sha(ROOT/manifest['signature']['config'][key])!=expected:raise ValueError('Input changed')
    changes=0;reference_rows=[]
    references={r['schema_id']:r for r in previous_review['items'] if r['target']}
    for r in rows:
        cs=r['candidates'];old_cs=old_by_id[r['schema_id']]['primary']['rrf']
        changes+=int(cs[0]['term']['iri']!=old_cs[0]['iri'])
        for c in cs:
            if r['kind'] not in c['term']['kinds'] or c['term']['deprecated']:raise ValueError('Invalid modeling kind/deprecated candidate')
            if set(c['channel_ranks'])-{'dense','bm25'}:raise ValueError('Unexpected channel')
            if abs(c['rrf_score']-sum(1/(60+x) for x in c['channel_ranks'].values()))>1e-12:raise ValueError('RRF mismatch')
        ref=references.get(r['schema_id'])
        if ref:
            iri=ref['target']['iri']
            previous=next((i for i,c in enumerate(old_cs,1) if c['iri']==iri),None)
            current=next((i for i,c in enumerate(cs,1) if c['term']['iri']==iri),None)
            reference_rows.append({'schema_id':r['schema_id'],'target_iri':iri,'previous_review_status':ref['status'],
                'old_rrf_top10_rank':previous,'new_rrf_top10_rank':current})
    priority=[r for r in reference_rows if r['previous_review_status'] in ('priority_reference','conditional_pattern')]
    report={'status':'passed','schema_elements':len(rows),'candidate_pairs':sum(len(r['candidates']) for r in rows),
        'counts_by_kind':dict(Counter(r['kind'] for r in rows)),
        'target_terms':manifest['target_terms'],'source_views':manifest['source_views'],'target_views':manifest['target_views'],
        'source_vector_shape':list(source.shape),'target_vector_shape':list(target.shape),'score_shape':list(scores['dense'].shape),
        'top1_changed_elements':changes,'prior_priority_and_conditional_pairs':len(priority),
        'prior_reference_rrf_top10_presence':{'old':sum(r['old_rrf_top10_rank'] is not None for r in priority),
                                             'new':sum(r['new_rrf_top10_rank'] is not None for r in priority)},
        'reference_rank_changes':reference_rows,'api_calls':0,'source_inputs_unchanged':True,
        'limitations':['Rank checks use previous assistant-inspected reference candidates, not independent human gold.',
            'Old/new methods also differ in query wording, document views and deprecated-term filtering; not an isolated multiview ablation.',
            'Candidate presence or rank changes do not prove correct mappings or general ontology alignment quality.']}
    save(output/'retrieval_validation.json',report)
    labels=lambda cs:'；'.join('/'.join(c.get('labels',[])) or c['iri'].rsplit('/',1)[-1] for c in cs)
    lines=['# 四题Schema多视图检索结果','',
        f"已检索{len(rows)}个Schema元素，生成{report['candidate_pairs']}对候选。目标库去除废弃术语后共{report['target_terms']}项。",
        f"本地名称/定义共{report['source_views']}个视图，FIBO名称/定义/IRI末尾共{report['target_views']}个视图。",
        '采用已有BGE-small-en-v1.5、最佳视图余弦与BM25/RRF。未调用DeepSeek，未运行作者示例，未生成或采纳OWL映射。',
        '', '## 与上次检索比较','',
        f"{changes}/26项的首位候选发生变化。此前8个优先/条件参考对，在RRF前10中的出现数由{report['prior_reference_rrf_top10_presence']['old']}变为{report['prior_reference_rrf_top10_presence']['new']}。",
        '**这不是匹配准确率或召回率。** 参考对来自此前助手核对；其中一些需要改变建模，不能当作等价金标。两次检索的查询构造、目标文字和废弃过滤均不同，不能将变化全部归因于多视图。',
        '', '| 本地元素 | 之前RRF前3 | 本次RRF前3 |', '|---|---|---|']
    for r in rows:
        values=[r['schema_id'],labels(old_by_id[r['schema_id']]['primary']['rrf'][:3]),labels([c['term'] for c in r['candidates'][:3]])]
        lines.append('| '+' | '.join(v.replace('|','/') for v in values)+' |')
    lines+=['','## 原参考候选的名次变化','','| 本地元素 | 参考候选 | 原RRF前10名次 | 新RRF前10名次 | 原核对类型 |','|---|---|---|---|---|']
    for r in reference_rows:
        values=[r['schema_id'],r['target_iri'].rsplit('/',1)[-1],str(r['old_rrf_top10_rank'] or '未进入'),str(r['new_rrf_top10_rank'] or '未进入'),r['previous_review_status']]
        lines.append('| '+' | '.join(values)+' |')
    lines+=['','## 文件说明','',
        '- candidates.json：本地schema_id、kind、element；candidates为候选。term含IRI/名称/定义/类型/父项/定义域/值域/原文件；namespace区分FIBO和导入，deprecated标记废弃，restrictions列OWL限制，endpoint_labels显示相关端点名称。',
        '- 候选dense_cosine为最佳视图余弦、bm25_score为最佳查询视图的词项分数、rrf_score为名次融合；channel_ranks给出两路排名，reverse_backfill为反向补充标记，本次关闭。分数不是正确概率。',
        '- source_views.json/target_views.json：row为对应实体/术语行，text为编码文字，目标还包含iri。',
        '- source_view_vectors.npy、target_views/vectors.npy：归一化向量；scores.npz：dense和bm25完整元素×术语得分。',
        '- retrieval_manifest.json：signature记录输入摘要/配置/模型/格式；各sha256用于验证文件，elements/target_terms/source_views/target_views记录规模。',
        '- retrieval_validation.json：status离线检查，schema_elements/candidate_pairs数量，向量及得分shape，top1_changed_elements首位变化数，reference_rank_changes逐对名次，api_calls本阶段API调用数，limitations范围说明。',
        '', '完整字段说明也见docs/alignment_workbench_zh.md。下一阶段可以让DeepSeek核对这些候选；当前没有自动开始API判断，也没有将候选当作批准的CAT锚点。']
    (output/'retrieval_report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('reference_rank_changes','limitations')},ensure_ascii=False,indent=2))


if __name__=='__main__':run()
