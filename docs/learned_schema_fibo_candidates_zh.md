# 新生成本体的FIBO候选：文件说明

输入是逐题试验得到的 `outputs/sequential_schema_35_v1/schema_final.json`，共94个类、81个对象属性、57个数据属性。54条约束和54个函数不属于本次术语检索对象。

查询使用名称、定义及父类/定义域/值域名称，不再拼入整段无关财报正文。复用本地BGE-small-en-v1.5向量索引。主检索限定同类型；另外检索其他两种类型用于发现需要重构的表示。

输出目录：`outputs/learned_schema_fibo_candidates_v1`。原Schema、OWL、实例图和函数没有修改。

## 当前完成范围

232项已完成检索；自动批量审核被API的402计费错误中止，没有已完成的模型审核。助手基于本地定义重点检查13项，其中12项有可参考候选、1项明确不宜直接对应，其他219项尚未逐项判断。这不是正确率统计，也不是独立人工金标。

部分重点参考来自扩大本地索引查找，不能全部说成embedding/RRF前10已经召回。

## 文件和字段

### manifest.json

- schema_sha256、fibo_index_sha256：锁定源Schema和本体索引。
- schema_elements、counts_by_kind：元素总数及三种类型数量。
- query_format：查询文本组成。
- primary_scope、alternative_scope：同类型主检索与跨类型诊断。
- review_budget：拟送审的候选选取规则，前5 RRF与前5 dense去重，再加最多4个跨类型候选。
- rrf_channels、rank_constant、channel_window：BM25/语义/名称三个渠道、常数60、每路前50。
- query_shape：查询向量矩阵形状232×384。
- ontology_modified：是否修改原本体，当前false。

### candidates.json

- schema_id、kind：本地元素编号、class/object_property/data_property类型。
- element：原元素完整定义和证据。
- local_endpoints：属性定义域/值域对应的本地类信息。
- primary.dense、primary.rrf：同类型候选前10。
- alternative_kinds.dense、alternative_kinds.rrf：其他两种类型混合池的候选前10。
- review_candidates：计划送审的去重短名单；出现于列表不等于审核通过。
- 候选的iri/labels/definitions/kinds：地址、名称、定义、类型。
- parents/domains/ranges/source_files：上位术语、定义域、值域及来源文件。
- dense_cosine、bm25_score、name_score、rrf_score、channel_ranks：相似度、各渠道分数、融合分数和名次，不是正确概率。

### queries.json、query_vectors.npy

row是矩阵行号，从0开始；schema_id对应哪个本地元素；query_text是实际编码文字。npy保存归一化向量。

### automatic_review_status.json

status记录计费错误中止；http_status为402；completed_reviews为0；external_calls_stopped说明已停止继续调用；ontology_modified为false。402提示需检查API计费状态，但不能仅凭本文件推断账户具体余额。

### manual_review.json

schema_sha256锁定源版本，review_origin说明助手基于本地定义核对，非独立人工金标。items每项：

- schema_id、local_kind、local_definition、local_source_evidence：本地编号、类型、定义与原始出处。
- verdict：useful_candidate有参考价值；reject_candidate不宜对应。不是已采纳的逻辑映射。
- suggested_relation：broader_reference上位参考；related_reference相关参考；requires_remodeling需改变表示后再考虑；拒绝时为null。
- targets：一个或多个参考候选，含iri、labels、definitions、kinds、parents、domains、ranges。
- targets.retrieval_ranks：在原主/跨类型dense/RRF前10中的名次；没有进入则为空。
- targets.discovery：retrieved_top10来自已保存的前10；expanded_local_index_lookup表示另行在本地索引找出的参考。
- reason：核对理由。
- local_schema_issue：本地建模可能存在的问题，例如工具与指标混淆；无额外意见为null。

不同targets可能只是更宽概念或不同表示层的组成部分，不能整批等价映射。例如本金的Principal在FIBO是Aspect，MonetaryAmount是货币金额，两者用途不同。

### offline_summary.json、report_zh.md

schema_elements_retrieved为232；focused_elements_checked为13；remaining_elements_not_adjudicated为219；focused_verdicts只统计这13项；automatic_review_status说明API审核中止；ontology_unchanged核对原Schema仍未变化；review_scope说明范围。中文报告列出逐项参考与使用条件。

## 恢复自动审核

确认API计费可用后，运行 `review_learned_schema_fibo.py --stage review`，完成后再运行 `--stage report`。模型结果另存decisions.json，不替代助手核对记录，也不直接写入OWL。

decisions.json的decisions每项包括schema_id、decision、selected_iri、mapping_relation、confidence、reason、source_evidence_ids、local_schema_issue；外层记录来源、源文件哈希、提示词版本和请求键。只有真正完成后才会生成完整模型审核文件。
