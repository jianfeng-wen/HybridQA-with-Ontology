# 类、对象属性和数据属性的检索实验

## 本轮改动

保留上一轮输出，另用 `outputs/multikind_retrieval_v1` 保存结果。复用59个原训练概念、完整索引和原embedding模型；查询文字逐字沿用上一轮拼接规则。

本轮允许的索引内容是2029个类、766个对象属性、221个数据属性。38个注释属性不参与。每个概念只编码一次，同一个向量用于所有比较。

比较四组：

| 方案 | 方法 | 候选范围 |
|---|---|---|
| dense_class | 仅embedding | 类 |
| rrf_class | BM25+embedding+名称相似度的纯RRF | 类 |
| dense_all | 仅embedding | 类+对象属性+数据属性 |
| rrf_all | 同样的RRF | 类+对象属性+数据属性 |

每组最终均保留10个候选。所有组使用同一个允许属性的审核提示词，重新审核；与昨天的审核结果不同不一定是检索变化。只检索类的候选列表会逐项与上一轮比对。

另外，三种类型各自单独检索的前10个也保存，方便检查被混合排名挤掉的候选；这些额外列表没有再单独提交模型审核。

## 文件用途和字段

### manifest.json：实验配置与来源

- `version`：实验版本。
- `model`：embedding模型名。
- `concept_count`：查询概念数。
- `term_count_by_kind`：索引中各类术语的数量。
- `allowed_kinds`：这轮允许的三种类型。
- `arms`：四组方案名称。
- `top_k`：最终候选数10。
- `rrf_channels`、`rrf_constant`、`channel_window`：融合渠道、公式常数60、每路保留50个。
- `query_policy`：查询如何拼接，和上一轮一致。
- `input_hashes`：原检索结果、本体索引、本体向量及训练Schema的哈希，核对是否被修改。
- `query_shape`：59行、384列，每行一个查询向量。
- `query_vectors_sha256`、`queries_sha256`、`implementation_sha256`：向量、查询文字、实现版本的校验值。
- `class_replay_matching_counts`：只检索类时，与上一轮前10个候选完全相同的查询数。
- `limitations`：实验局限。

### query_vectors.npy、queries.json：补存的数据集端编码

`query_vectors.npy` 是59×384的归一化向量矩阵。对应关系保存在 `queries.json`：

- `row`：矩阵第几行，从0开始。
- `concept_id`、`context_id`：哪个概念、来自哪份财报上下文。
- `query_text`：真正送进embedding模型的完整查询文字。

FIBO端仍复用 `outputs/hybrid_vectors/vectors.npy`，每行IRI对应其 `metadata.json` 的 `iris` 同序条目。

### retrieval_comparison.json：检索结果

- `concept_id`、`context_id`、`label`、`semantic_role`、`evidence`、`split`：原概念编号、来源、名称、角色、原文证据和原分组。
- `methods`：四组前10个候选，键为 `dense_class`、`rrf_class`、`dense_all`、`rrf_all`。
- `by_kind`：按 `class`、`object_property`、`data_property` 分开保存；每种类型下又有 `dense` 和 `rrf` 的前10个。
- `class_replay_matches_v1`：两个只检索类的列表是否和上一轮一致。
- 候选中的 `iri`、`labels`、`definitions`、`kinds`：地址、名称、定义和类型。
- `parents`、`domains`、`ranges`、`source_files`：上位术语、定义域、值域和本体来源。
- `dense_cosine`、`bm25_score`、`name_score`：各渠道原始分数，不是正确概率。
- `rrf_score`、`channel_ranks`：融合得分和各渠道名次。未进入某渠道前50时，该渠道无贡献。

### 四个子目录中的 decisions.json：模型审核

外层 `review_origin` 表示模型审核；`model` 是模型名；`prompt_sha256` 和 `retrieval_sha256` 锁定提示词、候选文件版本。

每条 `decisions` 的字段：

- `concept_id`：本地概念编号。
- `decision`：`select_reference`选择；`no_suitable_candidate`拒绝当前列表；`uncertain`不确定。
- `selected_iri`：选择的IRI；未选则null。
- `mapping_relation`：类可用 `exact_reference`含义对应、`broader_reference`较宽概念、`related_reference`相关引用、`type_assignment`主体的类型归属；属性必须使用 `property_reference`。
- `property_usage`：属性可能如何连接主体和对象/字面值的说明；类或未选时为null。它是模型解释，不是已完成的实例绑定。
- `rationale`：审核理由。
- `source_evidence_ids`：所引用的原文位置，程序检查位置是否存在。

属性不能以类等价、类上位关系的方式被接受。程序只检查类型和证据位置是否合法，具体语义仍需独立核对。

### schema.json、task.owl：四份候选Schema

保留原类、属性和实例约束。词汇项新增或更新 `external_reference`、`review_decision`、`alignment`。`alignment` 中：

- `mapping_relation`、`rationale`、`source_evidence_ids`：引用关系、理由和原文依据。
- `property_usage`、`selected_kinds`：属性使用说明及候选类型。
- `review_status`：模型提议，未经人工确认。
- `logical_effect`：`annotation_only`，只写注释。

没有把概念名强行变成属性，没有新增实际谓词绑定或等价/子类公理。`task.owl`仅导出原结构与外部引用注释。

### comparison_report.json、report_zh.md：实验结果

- `concept_count`：总查询数。
- `arms.*.decisions`：模型选择、拒绝、不确定的数量。
- `top10_type_counts`：59个列表共590个候选中，各类型出现多少次；同一IRI在不同查询中重复出现会重复计数。
- `concepts_with_property_candidate`：前10含对象属性或数据属性的查询数。
- `selected_type_counts`：模型选择了多少类/对象属性/数据属性引用。
- `selections`：被选引用及其名称、类型和审核理由。
- `changed_decisions`：新提示词下，只检索类和混合检索之间变化的逐项决策。
- `accuracy`：没有独立金标时保持null。
- `accuracy_reason`、`property_dataset_limit`：为什么不能将接受数量当准确率，以及原输入主要是概念提及而非完整关系槽位的限制。
- `engineering_audit_file`：针对模型属性提议的工程核对文件名。

### engineering_audit.json：错误风险的逐项核对

`review_origin` 表示助手检查原文和定义，不冒充独立人工金标；`scope` 说明只是针对性反例核对。

`items` 中每项包括：`concept_id`、`label` 本地概念；`selected_iri`、`selected_labels` 模型选择的目标；`candidate_definition`、`candidate_domains`、`candidate_ranges` 候选定义、定义域、值域；`source_evidence` 原文；`verdict` 核对结论（`reject_direct_binding` 表示不应直接绑定）；`reason` 具体原因。

这个文件不修改原模型响应，也不把候选注释升级为实际映射。报告会单独列出这些反例。

### validation_report.json：验证结果

- `original_input_hashes_match`：原文件是否保持不变。
- `query_vectors`：保存的向量和查询文字哈希、矩阵形状、数值有效性、归一化检查。
- `arms.*.structures_unchanged`：类、对象属性、数据属性和实例约束是否保持原样。
- `task_only_hermit`：每份任务OWL的一致性和不可满足类检查；不是映射语义验证。
- `scope`：验证范围说明。

`cache` 保存模型调用结果，便于恢复；不充当独立参考答案。

## 运行

```powershell
& 'D:\conda_envs\envs\fibo-hybridqa\python.exe' scripts/run_multikind_retrieval.py --stage all
```

可单独运行 `prepare`、`review`、`report`、`validate`。默认输出新目录，不覆盖上一轮实验。
