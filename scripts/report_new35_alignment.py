"""Audit and report the new35 Schema alignment; never assert mappings."""
from collections import Counter
from pathlib import Path
import json
import numpy as np
from rdflib import Graph,RDFS,URIRef
from fibo_hybridqa.alignment_workbench import Workbench,ROOT,read,save,sha,Decision

CONFIG=ROOT/'configs/alignment_workbench_new35_v5.json'
LABELS={'exact':'等价建议（未批准）','broader':'目标更宽，可作上位参考','related':'仅相关',
    'requires_remodeling':'需要改变建模','none':'前10中未选择','uncertain':'不确定'}


def md(value):return str(value).replace('|','/').replace('\n',' ')
def link(path,label=None):return '['+(label or path.name)+']('+str(path.resolve()).replace('\\','/')+')'


def run():
    w=Workbench(CONFIG);w.unchanged();out=w.paths['output']
    guarded=read(out/'frozen_inputs_before.json')
    assert all(sha(ROOT/path)==digest for path,digest in guarded.items()),'Frozen experiment inputs changed'
    rows=read(out/'candidates.json');manifest=read(out/'retrieval_manifest.json')
    review=read(out/'simple_review.json');cat=read(out/'cat_candidates.json')
    assert review['input_hashes']==w.input_hashes==cat['input_hashes']==manifest['signature']['inputs']
    assert sha(out/'candidates.json')==manifest['candidates_sha256']
    assert len(rows)==199 and len(review['items'])==199
    initial={d['schema_id']:d for d in review['items']}
    rechecks=read(out/'rechecks.json')
    assert rechecks['first_pass_sha256']==sha(out/'simple_review.json')
    assert rechecks['candidates_sha256']==sha(out/'candidates.json') and rechecks['input_hashes']==w.input_hashes
    follow={d['schema_id']:d for d in rechecks['items']}
    decisions={**initial,**follow}
    assert len(decisions)==len(rows) and set(decisions)=={r['schema_id'] for r in rows}
    source=np.load(out/'source_view_vectors.npy',allow_pickle=False)
    target=np.load(out/'target_views/vectors.npy',allow_pickle=False)
    scores=np.load(out/'scores.npz',allow_pickle=False)
    for matrix in (source,target):
        assert np.isfinite(matrix).all() and np.allclose(np.linalg.norm(matrix,axis=1),1,atol=1e-5)
    assert source.shape[0]==manifest['source_views'] and target.shape[0]==manifest['target_views']
    assert sha(out/'source_view_vectors.npy')==manifest['source_view_vectors_sha256']
    assert sha(out/'target_views/vectors.npy')==manifest['target_view_vectors_sha256']
    assert scores['dense'].shape==scores['bm25'].shape==(len(rows),manifest['target_terms'])
    final=[]
    for row in rows:
        d=decisions[row['schema_id']]
        checks=[(initial[row['schema_id']],'api_cache')]
        if row['schema_id'] in follow:checks.append((d,'api_cache_recheck'))
        for record,cache in checks:
            Decision.model_validate({k:record[k] for k in Decision.model_fields})
            assert not record['approved']
            assert set(record['source_evidence_ids'])<={e['source_id'] for e in row['element']['evidence']}
            assert (out/cache/(record['request_key']+'.json')).is_file()
            offered={c['term']['iri'] for c in row['candidates']}
            assert record['selected_iri'] is None or record['selected_iri'] in offered
        for c in row['candidates']:
            assert row['kind'] in c['term']['kinds'] and not c['term']['deprecated']
            assert abs(c['rrf_score']-sum(1/(w.config['rank_constant']+r) for r in c['channel_ranks'].values()))<1e-12
        selected=next((c for c in row['candidates'] if c['term']['iri']==d['selected_iri']),None)
        assert (selected is None and d['selected_iri'] is None) or selected is not None
        if d['relation'] in ('none','uncertain'):assert selected is None
        else:assert selected is not None
        final.append({'schema_id':row['schema_id'],'kind':row['kind'],'label':row['element']['label'],**d,
            'first_relation':initial[row['schema_id']]['relation'],
            'decision_source':'targeted_recheck' if row['schema_id'] in follow else 'first_pass',
            'selected_rank':None if selected is None else row['candidates'].index(selected)+1,
            'target':None if selected is None else selected['term'],
            'top3':[{'iri':c['term']['iri'],'labels':c['term']['labels'],'namespace':c['term']['namespace']} for c in row['candidates'][:3]]})
    counts=dict(Counter(d['relation'] for d in final))
    selected=[d for d in final if d['target']]
    g=Graph().parse(w.paths['schema_owl'])
    named_edges=[{'child':str(a),'parent':str(b)} for a,b in g.subject_objects(RDFS.subClassOf) if isinstance(a,URIRef) and isinstance(b,URIRef)]
    summary={'status':'completed','elements':len(rows),'counts_by_kind':dict(Counter(r['kind'] for r in rows)),
        'candidate_pairs':sum(len(r['candidates']) for r in rows),'target_terms':manifest['target_terms'],
        'model':review['model'],'first_pass_counts':dict(Counter(d['relation'] for d in review['items'])),
        'rechecked_elements':list(follow),'model_response_records':len(review['items'])+len(follow),'model_proposal_counts':counts,
        'selected_namespace_counts':dict(Counter(d['target']['namespace'] for d in selected)),
        'approved_mappings':0,'cat_status':cat['status'],'approved_cat_anchors':cat['approved_anchors'],
        'cat_candidates':len(cat['candidates']),'source_named_subclass_edges':named_edges,
        'source_vector_shape':list(source.shape),'target_vector_shape':list(target.shape),
        'score_shape':list(scores['dense'].shape),'input_hashes':w.input_hashes,
        'evidence_iri_type_rrf_and_vector_checks':'passed','frozen_schema_modified':False,
        'frozen_experiment_inputs_unchanged':True,'guarded_file_hashes':guarded,
        'review_cautions':['reportingDateValue的requires_remodeling来自JSON date与目标string的对照；实际源OWL已有ISO日期字符串兼容导出，是否还需改动必须对照实际OWL核实。'],
        'limitations':['候选核对是模型建议，没有人工金标，不能报告匹配准确率。',
            'none仅表示未从本次前10候选中选择，不证明整个FIBO没有对应。',
            'broader表示目标更宽，不是等价；属性还需核对定义域、值域与实例表示。',
            '沿用上次OLaLa/Zamazal方法适配版，不是作者完整实现或全部复杂匹配模式。']}
    save(out/'review_final_proposals.json',{'input_hashes':w.input_hashes,'approved':False,'items':final})
    save(out/'review_summary.json',summary)
    lines=['# 新35题Schema的FIBO候选检索与核对','',
        '输入为本次35题训练最终冻结的Schema。整个匹配实验独立保存，不修改原Schema、OWL、实例图或冻结函数库。',
        '沿用上次工作台：OLaLa思想的多视图Embedding检索，加BM25/RRF，再用.env中的DeepSeek进行语义核对。Zamazal部分沿用需等价类锚点的CAT结构检测；这不是作者两个项目的完整复现。',
        '', '## 本次结果','',
        f"检索{len(rows)}项：44类、58对象属性、97数据属性。共{summary['candidate_pairs']}对候选，目标库包含{summary['target_terms']}个未废弃类/属性（含FIBO导入）。51条约束未作为独立元素检索，本轮没有专门对齐约束公理。",
        f"语义核对模型：{review['model']}。199项首轮完成后，对{len(follow)}项存在方向、建模角色或数据类型疑问的已选候选单独复核，首轮不覆盖。最新模型建议分组如下；均未批准：",'',
        '| 建议类型 | 数量 |','|---|---:|']
    for kind in LABELS:lines.append(f'| {LABELS[kind]} | {counts.get(kind,0)} |')
    lines+=['',f"被选候选的来源：{summary['selected_namespace_counts']}。Commons是FIBO的导入本体，不能称为FIBO原生术语。",
        '检索分数不是匹配概率；模型建议也不是已经成立的等价或上位公理。本次没有自动往OWL写任何映射。',
        '针对性复核使用相同候选，但给出具体疑问；不能把复核当独立金标，首轮与复核的变化也说明模型对提示敏感。完整变动如下：',
        *[f"- {sid}：{LABELS[initial[sid]['relation']]} → {LABELS[d['relation']]}。{d['reason_zh']}" for sid,d in follow.items()],
        '', '程序核对提醒：reportingDateValue的“需改变建模”来自JSON中date与目标string的对照。当前源OWL已经使用ISO日期字符串兼容导出，因此不能据此断言还必须修改本体；该项应进一步对照实际OWL范围和日期类角色核实。没有据此改动原文件。',
        '', '## Zamazal CAT情况','',
        f"CAT状态：`{cat['status']}`；已确认等价锚点{cat['approved_anchors']}个；生成复杂候选{len(cat['candidates'])}个。",
        f"本地Schema有{len(named_edges)}条具名子类边。CAT适配版寻找“本地子类 ↔ 目标锚点类 AND 某关系 SOME 某子类”的一跳模式。",
        '如果没有可靠的类等价锚点，程序会记录needs_approved_anchors并停止结构展开；这不是证明FIBO不存在复杂对应，也不能把上位建议充当等价锚点。',
        '', '## 选中的参考候选','',
        '| 本地元素 | 类型 | 模型建议 | 候选名称与来源 | RRF名次 | 理由 |', '|---|---|---|---|---:|---|']
    for d in selected:
        target=d['target'];label=' / '.join(target['labels']) or target['iri'].rsplit('/',1)[-1]
        values=[d['schema_id'],d['kind'],LABELS[d['relation']],f"[{label}]({target['iri']}) ({target['namespace']})",d['selected_rank'],d['reason_zh']]
        lines.append('| '+' | '.join(md(v) for v in values)+' |')
    lines+=['','## 全部199项的核对','',
        '| 本地元素 | 类型 | 模型建议 | 前3候选 | 理由 |','|---|---|---|---|---|']
    for d in final:
        top='；'.join('/'.join(t['labels']) or t['iri'].rsplit('/',1)[-1] for t in d['top3'])
        lines.append('| '+' | '.join(md(v) for v in [d['schema_id'],d['kind'],LABELS[d['relation']],top,d['reason_zh']])+' |')
    lines+=['','## 文件位置和字段','']
    files=[('输入Schema',w.paths['schema']),('运行配置',CONFIG),('全部候选',out/'candidates.json'),
        ('模型首轮判断',out/'simple_review.json'),('含候选定义的核对汇总',out/'review_final_proposals.json'),
        ('结果统计与审计',out/'review_summary.json'),('针对性复核',out/'rechecks.json'),('CAT状态',out/'cat_candidates.json')]
    for label,path in files:lines.append('- '+label+'：'+link(path))
    lines+=['',
        '- candidates.json：schema_id本地元素ID；kind为class/object_property/data_property；element为本地定义；candidates为前10候选。',
        '- 每个候选：term保存IRI、labels名称、definitions定义、kinds类型、parents父项、domains/ranges定义域和值域、restrictions限制、source_files原文件、namespace来源、deprecated废弃标记；dense_cosine语义相似度、bm25_score词项得分、rrf_score融合分数、channel_ranks各路名次。',
        '- simple_review.json：input_hashes锁定输入版本，model模型名，items逐项判断；simple_decisions/保存单项JSON。',
        '- review_final_proposals.json：schema_id/kind/label为本地信息；selected_iri选中目标或null；relation为exact等价建议、broader目标更宽、related相关、requires_remodeling需改变表示、none未选、uncertain不确定；reason_zh理由，source_evidence_ids为原Schema证据位置，required_changes为必要改动，selected_rank是候选排名，target完整目标定义，top3前三候选；first_relation保留首轮类别，decision_source区分首轮与复核；approved=false表示未采纳。',
        '- recheck_requests.json保留复核疑问concern、首轮判断和原候选；rechecks.json保留复核判断、prior_relation、concern及输入摘要；api_cache_recheck/保存对应API响应。首轮simple_review.json不覆盖。',
        '- review_summary.json：model_proposal_counts分类数量，selected_namespace_counts来源数量；cat_status/CAT数量记录结构匹配能否展开；source_named_subclass_edges列本地继承边；各shape记录矩阵规模；input_hashes及检查状态用于追溯。',
        '- cat_candidates.json：approved_anchors已确认锚点数，status为检测状态，candidates为复杂候选，scope为可检测的模式范围。',
        '- source_views.json/target_views.json：row指术语行，text是实际编码文字；目标另有iri。source_view_vectors.npy、target_views/vectors.npy是归一化向量；scores.npz中的dense/bm25为完整199×目标术语得分。',
        '- retrieval_manifest.json记录输入摘要、模型和检索配置；api_cache/保存请求数据、模型响应、用量与验证反馈，request_key用于关联，不含API密钥。',
        '- configs/alignment_workbench_new35_v5.json：schema/schema_owl为此次输入；fibo_index为本地Prod闭包索引；existing_vectors/model_cache为已有模型与向量目录；output为独立结果目录；env_file指向.env；anchors指向空锚点文件；top_k=10、rank_constant=60、channel_window=50控制检索；max_tokens=3000控制API输出；bidirectional_dense=false表示关闭反向补充。',
        '- configs/alignment_new35_v5_anchors.json：mappings为已确认等价类锚点列表，当前为空；note解释状态。没有把模型的上位建议填成锚点。',
        '- frozen_inputs_before.json：文件路径到SHA256的字典，锁定原S/OWL/F、训练/测试图与测试成绩；report脚本结束前逐一核对。review_cli.log为首轮判断命令行输出，不是新一轮判断。',
        '- scripts/recheck_new35_alignment.py执行7项指定疑问复核；scripts/report_new35_alignment.py检查版本、引用、模型响应缓存、类型、RRF公式及向量，并生成本报告和结果汇总。',
        '', '后续只有经过语义与结构核对的建议才考虑写入本体；当前不改变问答实验结果。']
    (out/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=True,indent=2))


if __name__=='__main__':run()
