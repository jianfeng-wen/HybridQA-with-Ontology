"""Audit and explain DeepSeek proposals; never assert mappings or CAT anchors."""
from collections import Counter
from fibo_hybridqa.alignment_workbench import Workbench,ROOT,read,save,sha,Decision

OUT=ROOT/'outputs/alignment_workbench_v1'


def run():
    w=Workbench();w.unchanged()
    rows=read(OUT/'candidates.json');lookup={r['schema_id']:r for r in rows}
    first=read(OUT/'simple_review.json');rechecks=read(OUT/'rechecks.json')
    if first['input_hashes']!=w.input_hashes or rechecks['input_hashes']!=w.input_hashes:raise ValueError('Input version mismatch')
    if rechecks['first_pass_sha256']!=sha(OUT/'simple_review.json') or rechecks['candidates_sha256']!=sha(OUT/'candidates.json'):raise ValueError('First-pass/candidate version mismatch')
    if len(first['items'])!=len(rows) or {r['schema_id'] for r in first['items']}!=set(lookup):raise ValueError('Incomplete first pass')
    follow={r['schema_id']:r for r in rechecks['items']};final=[];keys=set();warnings=[]
    for initial in first['items']:
        sid=initial['schema_id'];row=lookup[sid];decision=follow.get(sid,initial)
        for d,cache in [(initial,'api_cache')]+([(follow[sid],'api_cache_recheck')] if sid in follow else []):
            Decision.model_validate({k:d[k] for k in Decision.model_fields})
            if d['approved']:raise ValueError('Unexpected approved mapping')
            if not set(d['source_evidence_ids'])<={e['source_id'] for e in row['element']['evidence']}:raise ValueError('Unknown evidence')
            offered={c['term']['iri']:c['term'] for c in row['candidates']}
            if d['relation'] in ('none','uncertain'):
                if d['selected_iri'] is not None:raise ValueError('Invalid nonselection')
            elif d['selected_iri'] not in offered or offered[d['selected_iri']]['deprecated'] or row['kind'] not in offered[d['selected_iri']]['kinds']:
                raise ValueError('Invalid selected candidate')
            path=OUT/cache/(d['request_key']+'.json')
            if not path.is_file():raise ValueError('API response record missing')
            keys.add((cache,d['request_key']))
        selected=next((c for c in row['candidates'] if c['term']['iri']==decision['selected_iri']),None)
        notes=[]
        if selected:
            if row['kind']=='class' and selected['term']['restrictions']:
                notes.append('目标类含匿名OWL限制，必须另行核对实例建模；当前没有证明子类/等价关系。')
            if row['kind']!='class' and not selected['term']['domains']:
                notes.append('目标未显式声明定义域，不能据此认定兼容或不兼容。')
        if sid in follow:notes.append('首轮拒绝理由存在需复查之处；保留首轮与复核，不将复核视为独立金标。')
        if notes:warnings.append({'schema_id':sid,'notes':notes})
        final.append({'schema_id':sid,'kind':row['kind'],'local_label':row['element']['label'],**decision,
            'decision_source':'targeted_recheck' if sid in follow else 'first_pass',
            'first_relation':initial['relation'],'selected_rank':None if selected is None else row['candidates'].index(selected)+1,
            'target':None if selected is None else selected['term'],'audit_notes':notes})
    counts=dict(Counter(r['relation'] for r in final))
    summary={'status':'completed','model':first['model'],'elements':len(rows),
        'first_pass_counts':dict(Counter(r['relation'] for r in first['items'])),
        'rechecked_elements':list(follow),'final_proposal_counts':counts,
        'selected_namespace_counts':dict(Counter(r['target']['namespace'] for r in final if r['target'])),
        'model_response_records':len(keys),'approved_equivalence_mappings':0,
        'approved_cat_anchors':len(read(w.paths['anchors'])['mappings']),
        'input_hashes_unchanged':True,'candidate_and_evidence_checks':'passed','warnings':warnings,
        'limitations':['模型建议不是独立人工金标，不报告匹配准确率。',
            'none仅表示未从本项给出的10个候选中选择，不表示FIBO整体没有对应。',
            'broader只是上位参考建议，未自动生成subClassOf/subPropertyOf或通过映射后HermiT验证。',
            '三项复核受具体问题提示影响，两次判断变化表明还需要语义确认。']}
    save(OUT/'review_final_proposals.json',{'input_hashes':w.input_hashes,'items':final,'approved':False})
    save(OUT/'review_summary.json',summary)
    labels={'broader':'上位参考建议','none':'本次未选候选','uncertain':'仍不确定','exact':'等价建议，未批准',
            'related':'仅相关','requires_remodeling':'需重建模'}
    lines=['# DeepSeek核对26项FIBO候选','',
        '使用.env配置的DeepSeek真实API，逐项核对当前多视图检索结果。26项首轮完成，另复核3项；作者示例未运行，原Schema、OWL、实例图和函数库不修改。',
        '', '## 结果概况','',
        '首轮：4项上位参考、22项未选择。复核hasMeasureName、definesMeasure、CashFlowObservation后：',
        '- 5项上位参考建议，其中CashFlowObservation还需要调整数量值建模。',
        '- 2项仍不确定：hasMeasureName、definesMeasure。',
        '- 19项在本次候选中未选择。',
        '- 0项批准等价，0个已确认CAT锚点。',
        '', '| 本地元素 | 最新模型建议 | 候选 | 本次RRF名次 | 判断来源 | 理由 |', '|---|---|---|---|---|---|']
    for r in final:
        t=r['target'];target='—' if t is None else '['+'; '.join(t['labels'])+']('+t['iri']+')（'+t['namespace']+'）'
        values=[r['schema_id'],labels[r['relation']],target,str(r['selected_rank'] or '—'),r['decision_source'],r['reason_zh']]
        lines.append('| '+' | '.join(v.replace('|','/').replace('\n',' ') for v in values)+' |')
    lines+=['','## 为什么单独复核3项','',
        '首轮对hasMeasureName和definesMeasure声称“定义域/值域不匹配”，但目标的这些声明为空。空声明不能证明兼容，也不能证明不兼容。复核后两项均改为uncertain，未强制接受。',
        'CashFlowObservation首轮因目标是通用观测概念而拒绝，复核后认为第10名ObservedIndicatorValue可作更宽的模式参考。该类要求hasQuantityValue some ScalarQuantityValue；当前观测将金额直接存在数据属性上，因此不能据此立即加子类公理，需要补数量值结构并核对时间/期间角色。',
        '两次判断none→broader并不是已经证明映射正确，反映出LLM判断对提示和关系定义敏感。首轮原记录完整保留。',
        '', '## 接下来可以做什么','',
        '先核对4个较直接的上位参考（FiscalYear、hasDefinition、两个金额字段），并对CashFlowObservation准备“记录/数量值/单位/期间”的结构方案；不要为了启动CAT把上位关系伪造成等价锚点。',
        '当前没有已确认的简单类等价锚点，所以此轮不自动执行Zamazal CAT。需要的复杂匹配模式也不一定都是CAT，金额实体化属于另外的模式。',
        '', '## 新结果文件及字段','',
        '- simple_review.json：26项首轮模型判断；simple_decisions/为逐项记录。input_hashes锁定输入，model为模型名，items为结果。',
        '- recheck_requests.json：selection_basis说明为何复核，items保留具体concern、首轮判断与相同候选，不另挑新候选凑结果。',
        '- rechecks.json：3项针对性复核，保留first_pass_sha256/candidates_sha256/model/input_hashes；prior_relation为首轮类别，concern为复核缘由。',
        '- review_final_proposals.json：合并最新建议，仍approved=false。schema_id/kind/local_label是本地元素；selected_iri是所选IRI或null；relation表示exact等价建议、broader目标更宽、related仅相关、requires_remodeling需改建模、none未选、uncertain不确定。',
        '- reason_zh是理由，source_evidence_ids为原Schema证据位置，required_changes列必要修改，request_key可定位API响应；decision_source区分首轮/复核，first_relation保留首轮类别，selected_rank是所选候选RRF名次，target保留目标完整定义与约束，audit_notes为程序/助手复查提醒。',
        '- review_summary.json：first_pass_counts和final_proposal_counts分组数，rechecked_elements复核ID，selected_namespace_counts区分FIBO/Commons等来源，model_response_records为保存的模型响应记录数，approved_equivalence_mappings和approved_cat_anchors为已批准数，input_hashes_unchanged与candidate_and_evidence_checks为版本/引用检查，warnings和limitations为范围说明。',
        '- api_cache、api_cache_recheck：原始模型响应、usage、停止原因及格式验证反馈。request_key指向缓存文件，不含API密钥或请求头。',
        '', '这些结果是可核对的建议，不是已采纳的本体映射，也不是FIBO缺失术语的证明。']
    (OUT/'review_report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print({k:v for k,v in summary.items() if k not in ('warnings','limitations')})


if __name__=='__main__':run()
