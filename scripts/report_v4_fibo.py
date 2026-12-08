"""Record assistant inspection of saved retrieval and local RDF, not gold mappings."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import numpy as np
from rdflib import Graph,URIRef,OWL,RDFS,RDF,BNode
from retrieve_v4_fibo import ROOT,sha,save,namespace

OUT=ROOT/'outputs/v4_fibo_embedding_bm25'
F='https://spec.edmcouncil.org/fibo/ontology/'
C='https://www.omg.org/spec/Commons/'

# Explicit, reviewable assistant judgments, separate from automatic retrieval.
REVIEWS={
 'FreeCashFlowMeasure':('no_suitable_candidate',None,None,'EBITDA与自由现金流的公式不同；CashflowExpression是计算表达式，CashInstrument是金融工具，都不能等同自由现金流指标。'),
 'CashFlowLineItem':('no_suitable_candidate',None,None,'表格行指标不是结构性产品、互换或现金金融工具；候选缺少报表行指标这一建模角色。'),
 'CashFlowObservation':('conditional_pattern','requires_remodeling',F+'LOAN/LoansSpecific/GreenLoans/ObservedIndicatorValue','可参考带时间的指标观测模式；该类要求hasQuantityValue指向ScalarQuantityValue，当前把金额直接放在观测的数据属性上，需拆出数量值实体并核对时间/集合结构，不能直接等价。'),
 'FiscalYear':('priority_reference','broader_reference',F+'FND/DatesAndTimes/FinancialDates/CalendarPeriod','本地定义是截至12月31日的历年，可参考更宽的日历期间；不能据此把所有公司的财年都等同历年，建议明确起止日期。'),
 'CapitalExpendituresLineItem':('no_suitable_candidate',None,None,'资本支出不是资本溢价/实缴资本，也不是现金金融工具；候选未提供同角色的资本支出行指标。'),
 'EarningsPerShareLineItem':('no_suitable_candidate',None,None,'该类实际上涵盖股数、净利润、每股收益多种表格行；CommonShare是证券，AverageDailyEarnings是员工工资，均不对应。'),
 'WeightedAverageCommonSharesLineItem':('no_suitable_candidate',None,None,'加权平均流通普通股数的行指标不是普通股证券，也不是加权平均债券寿命或员工平均工资。可单独参考股数属性，但不把整类等价过去。'),
 'EarningsPerShareObservation':('conditional_pattern','requires_remodeling',F+'LOAN/LoansSpecific/GreenLoans/ObservedIndicatorValue','可参考指标观测+数量值的结构；必须保留basic/diluted口径、期间和数量单位，补全ScalarQuantityValue及观测结构，不直接继承或等价。'),
 'OperatingActivitiesLineItem':('no_suitable_candidate',None,None,'经营活动现金流行指标不是operating-level market交易市场；会计交易也不等同报表汇总指标。'),
 'observesLineItem':('no_suitable_candidate',None,None,'recordsTransaction记录会计交易，hasObservedValue指向被分析的StructuredCollection，均不是观测指向行指标的关系。'),
 'forFiscalYear':('conditional_pattern','requires_remodeling',F+'FND/Arrangements/Documents/hasReportingPeriod','用途相近，但FIBO值域为ExplicitDatePeriod；当前FiscalYear主要存年份整数。需补全明确期间起止并检查兼容性。此候选来自同次完整得分补查，不是本项前10。'),
 'definesMeasure':('no_suitable_candidate',None,None,'候选为交易、报价、金额等关系，不对应表格行与指标定义的联系；本地defines/reconciles混在同一描述也应澄清。'),
 'observesEpsLineItem':('no_suitable_candidate',None,None,'hasSharePaymentStatus描述股份缴款状态，reportsOn是更宽报告关系，不能直接取代观测指向EPS表行指标。'),
 'epsForFiscalYear':('conditional_pattern','requires_remodeling',F+'FND/Arrangements/Documents/hasReportingPeriod','报告期间关系有参考价值，但需要把年份实体补成明确日期期间；不能只改IRI而保留不兼容值域。'),
 'hasMeasureName':('generic_text_reference','broader_reference',C+'TextDatatype/hasTextValue','可作为文字值的通用上位参考，不专门表达名称。不能把财务指标名称映射为贷款/证券描述，也不因该结果宣称找到了财务专用概念。'),
 'hasDefinition':('priority_reference','broader_reference',C+'Designators/hasDescription','文字定义属于更宽的文字描述；这是FIBO导入的Commons属性，不是FIBO自有指标定义术语，也不等价于所有定义关系。'),
 'hasPurpose':('generic_text_reference','broader_reference',C+'TextDatatype/hasTextValue','只能参考通用文本值；RRF首位hasBusinessPurposeDescription的定义域是CommercialLoan，不能用于财务指标的管理层用途。'),
 'isGaapMeasure':('no_suitable_candidate',None,None,'isEstimate是估计值标志，不表示是否符合GAAP；其他布尔属性也不能仅凭数据类型相同就接受。'),
 'hasLimitation':('generic_text_reference','broader_reference',C+'TextDatatype/hasTextValue','只能作为通用文本值参考；hasSpreadRange是信用利差范围，hasInstrumentDescription是证券描述，并非指标使用局限。'),
 'hasLineItemLabel':('generic_text_reference','broader_reference',C+'TextDatatype/hasTextValue','可作为行标签文字的通用上位属性。hasAttentionLine/hasAddressLine是地址用途；检出的旧FIBO hasTag已废弃，且标签不一定是唯一标识。'),
 'amountInThousands':('priority_reference','broader_reference',F+'FND/Accounting/CurrencyAmount/hasAmount','decimal数值金额可参考更宽hasAmount；必须继续保留币种和倍率1000。直接替换IRI不会自动表达千单位或完成归一化。'),
 'yearValue':('no_suitable_candidate',None,None,'年份编号不是应计天数、指数值或金额；即使都是数字也不能对应。可另行研究日期期间建模，本轮不强制匹配。'),
 'hasEpsLineItemLabel':('no_suitable_candidate',None,None,'候选主要是股份数量/类别或地址行，不是EPS行的文字标签；召回的旧FIBO hasTag已废弃，未确认可直接用的专用属性。'),
 'hasShareBasis':('no_suitable_candidate',None,None,'basic/diluted是每股收益计算口径，不是普通股/优先股的证券类别，也不是股份已发行/流通数量。'),
 'weightedAverageSharesCount':('related_only','related_reference',F+'SEC/Equities/EquityInstruments/hasSharesOutstanding','同属股数主题，但hasSharesOutstanding是当前持有数量，当前字段是期间加权平均数且允许decimal；不能等价或直接替换其nonNegativeInteger属性，也不能仅据此声明子属性。'),
 'amountInMillions':('priority_reference','broader_reference',F+'FND/Accounting/CurrencyAmount/hasAmount','可参考通用金额属性；百万倍率1000000、币种和证据必须另存，不能与千单位字段不经换算直接合并。'),
}


def run():
    rows=json.loads((OUT/'candidates.json').read_text(encoding='utf-8'))
    manifest=json.loads((OUT/'manifest.json').read_text(encoding='utf-8'))
    index=ROOT/'outputs/fibo_index_complete.json'
    terms=json.loads(index.read_text(encoding='utf-8'))['terms'];lookup={t['iri']:t for t in terms}
    assert set(REVIEWS)=={r['schema_id'] for r in rows}
    scores=np.load(OUT/'scores.npz',allow_pickle=False);graphs={};review=[];audits={}
    for row_number,row in enumerate(rows):
        status,relation,iri,reason=REVIEWS[row['schema_id']]
        item={'schema_id':row['schema_id'],'kind':row['kind'],'label':row['element']['label'],
            'status':status,'suggested_relation':relation,'reason':reason,
            'source_evidence':row['element']['evidence'],'target':None}
        if iri:
            term=lookup[iri];ranks={}
            for scope in ('primary','alternative_kinds'):
                for mode in ('dense','bm25','rrf'):
                    for rank,c in enumerate(row[scope][mode],1):
                        if c['iri']==iri:ranks[scope+'.'+mode]=rank
            i=next(i for i,t in enumerate(terms) if t['iri']==iri)
            allowed=[j for j,t in enumerate(terms) if row['kind'] in t['kinds']]
            full_ranks={mode:sorted(allowed,key=lambda j:(-float(scores[mode][row_number,j]),terms[j]['iri'])).index(i)+1 for mode in ('dense','bm25')}
            item['target']={**term,'namespace':namespace(iri),'retrieval_top10_ranks':ranks,
                'full_same_kind_ranks':full_ranks,'dense_cosine':float(scores['dense'][row_number,i]),
                'bm25_score':float(scores['bm25'][row_number,i]),
                'discovery':'retrieved_top10' if ranks else 'same_run_full_scores_diagnostic'}
        review.append(item)
    # Inspect declarations/anonymous restrictions in local source RDF, including
    # attractive false positives and deprecated aliases omitted by lexical index.
    audited=set(i['target']['iri'] for i in review if i['target'])
    audited.update(t['iri'] for t in terms if t['iri'].endswith(('/hasTag','/hasBusinessPurposeDescription','/hasObservedValue','/MonetaryAmount','/AmountOfMoney')))
    for iri in sorted(audited):
        term=lookup[iri];statements=[];restrictions=[];deprecated=False
        for filename in term['source_files']:
            if filename not in graphs:graphs[filename]=Graph().parse(filename)
            g=graphs[filename];subject=URIRef(iri)
            for p,o in g.predicate_objects(subject):
                if p==OWL.deprecated and str(o).lower() in ('true','1'):deprecated=True
                if p in (RDFS.subPropertyOf,RDFS.domain,RDFS.range,OWL.equivalentProperty):statements.append({'predicate':str(p),'object':str(o)})
                if isinstance(o,BNode) and (o,RDF.type,OWL.Restriction) in g:
                    restrictions.append({str(p):str(v) for p,v in g.predicate_objects(o)})
        audits[iri]={'source_files':term['source_files'],'deprecated':deprecated,'statements':statements,'restrictions':restrictions}
    save(OUT/'rdf_checks.json',audits)
    save(OUT/'review.json',{'review_origin':'assistant inspection, not independent human gold or approved alignment',
        'schema_sha256':manifest['schema_sha256'],'candidates_sha256':sha(OUT/'candidates.json'),
        'items':review,'ontology_modified':False})
    summary={'schema_elements':len(rows),'counts_by_status':dict(Counter(r['status'] for r in review)),
        'target_namespace_counts':dict(Counter(r['target']['namespace'] for r in review if r['target'])),
        'exact_mappings_approved':0,'ontology_unchanged':sha(Path(manifest['schema_path']))==manifest['schema_sha256'],
        'limitations':['26元素的事后候选核对，不是匹配准确率/召回率评估。',
            '未确认合适候选仅指本次检索范围，不表示整个FIBO都没有。',
            '同次完整得分补查明确标记，不能算成本项前10检索命中。',
            '尚未写入等价/子类/子属性公理，也未进行映射后实例或问答实验。']}
    save(OUT/'summary.json',summary)
    lines=['# 四题Schema的FIBO候选：Embedding + BM25','',
        '输入为v4最终Schema：9类、5对象属性、12数据属性，共26项。4条约束是公理，不单独做术语检索。',
        '本地Prod-TBoxOnly导入闭包索引3054个术语；仅检索类/对象属性/数据属性，排除注释属性。包含FIBO、Commons及其他导入，来源分开标注。',
        '模型BAAI/bge-small-en-v1.5，384维；查询=名称+定义+父类或定义域/值域。BM25 k1=1.5、b=0.75；每路前50按RRF融合，k=60；没有名称相似度通道、没有手工同义词扩写。',
        '', '## 结果', '', '核对分组：'+json.dumps(summary['counts_by_status'],ensure_ascii=False)+'。',
        '**没有批准任何精确等价映射。** 推荐参考与“可以直接替换成FIBO”是两回事；原Schema、OWL、函数和实例图保持原样。',
        '', '| 本地元素 | 核对结果 | 候选及来源 | 建议关系 | 本项检索排名 | 说明 |', '|---|---|---|---|---|---|']
    labels={'priority_reference':'优先参考','conditional_pattern':'需调整建模后参考','generic_text_reference':'仅通用文本参考','related_only':'仅主题相关，勿替换','no_suitable_candidate':'未确认合适候选'}
    for r in review:
        t=r['target'];target='—' if not t else '['+'; '.join(t['labels'])+']('+t['iri']+')（'+t['namespace']+'）'
        ranks='—' if not t else ', '.join(k.replace('primary.','')+'#'+str(v) for k,v in t['retrieval_top10_ranks'].items()) or '前10未中；同次完整得分补查'
        values=[r['schema_id'],labels[r['status']],target,r['suggested_relation'] or '—',ranks,r['reason']]
        lines.append('| '+' | '.join(v.replace('|','/').replace('\n',' ') for v in values)+' |')
    lines+=['','## 最值得先考虑的内容','',
        '- 金额字段参考FIBO hasAmount，但千/百万倍率和币种继续作为独立信息，不等价。',
        '- 财年参考CalendarPeriod；报告期间关系参考hasReportingPeriod前，先补明确起止日期，保证值域兼容。',
        '- 观测类可参考ObservedIndicatorValue的结构，但需要数量值实体，而非仅改一个类名。',
        '- 文本定义可参考Commons hasDescription；通用文字值匹配不算财务专用概念覆盖。',
        '- 加权平均股数与流通股数、自由现金流与EBITDA、basic/diluted与股票类别，均不等价。',
        '', '## 检索质量暴露的问题', '',
        '属性查询中加入完整财务定义域后，现金流/股票词会压过属性本身的含义。forFiscalYear的hasReportingPeriod没有进入本项前10，而在另一条同义用途关系epsForFiscalYear的dense第10被发现。RRF高分不能代替定义与值域核对。',
        '索引没有展开所有匿名限制、废弃标记及等价别名，故进一步读取原始RDF，记录在rdf_checks.json。比如旧FIBO hasTag已经deprecated，不能因向量相似直接采用。',
        '', '## 文件与字段', '',
        '- manifest.json：输入与向量索引摘要、模型、查询维度、检索范围、BM25/RRF参数；ontology_modified=false表示未改本体。',
        '- queries.json：row为向量行号，schema_id本地元素，kind元素类型，query_text实际编码/检索文字。query_vectors.npy为26×384归一化查询向量。',
        '- scores.npz：dense、bm25完整得分矩阵，列顺序与outputs/hybrid_vectors/metadata.json的iris一致。',
        '- candidates.json：element原定义；primary同类型，alternative_kinds跨类型诊断；dense/bm25/rrf分别为三套前10。iri/labels/definitions/kinds/parents/domains/ranges/source_files来自本体；namespace区分FIBO和导入；dense_cosine/bm25_score/rrf_score为得分，channel_ranks为前50中的名次，review_status=pending表示召回本身不批准映射。',
        '- review.json：items每项包含schema_id/kind/label、status判断、suggested_relation建议关系、reason理由、source_evidence原依据、target候选；target.retrieval_top10_ranks记录各列表前10排名，full_same_kind_ranks记录同类型完整得分排名，discovery区分正常前10召回和补充查验。',
        '- rdf_checks.json：deprecated是否废弃，statements记录定义域/值域/父属性/等价属性，restrictions记录匿名OWL限制，source_files为核对原文件。',
        '- summary.json：counts_by_status分组数量，target_namespace_counts有参考目标的来源数量，exact_mappings_approved已批准等价数，ontology_unchanged源Schema摘要核对，limitations解释范围。',
        '', '这份判断是助手基于本地定义与部分原始OWL公理的核对，不是独立人工金标；没有进行全本体推理验证或自动写入映射。']
    (OUT/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
