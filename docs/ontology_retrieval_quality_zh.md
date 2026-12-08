# Embedding 与 RRF：观察本体构建质量

## 本轮做什么

固定六组实验中的59个训练概念和10份原始上下文。比较原字符串检索、embedding检索、BM25+embedding+名称相似度的RRF融合。复用本地 `BAAI/bge-small-en-v1.5` 和已校验哈希的FIBO向量索引。

流程：原始概念和表文证据 → 三种候选列表 → 同提示词模型审核 → 三份候选Schema → 独立参考标注后的质量指标。

本轮不会重新训练embedding模型，也不会把候选排名当成语义正确的证明。

## 执行

在项目目录用已有conda环境执行：

```powershell
& 'D:\conda_envs\envs\fibo-hybridqa\python.exe' scripts/run_ontology_retrieval_quality.py --stage all
```

可分别使用 `prepare`、`review`、`report`、`validate`。审核有缓存，恢复时复用已完成且输入、提示词、模型配置相同的批次。默认结果目录为 `outputs/ontology_retrieval_quality_v1`。原冻结实验文件保持原样。

## 文件和字段

### manifest.json：实验设置和来源

| 字段 | 含义 |
|---|---|
| version | 实验数据格式版本 |
| model | embedding模型名称 |
| concept_count / context_count | 概念数、原始上下文数 |
| methods | lexical字符串、dense语义、rrf融合 |
| top_k | dense/RRF最终保留候选数，当前10 |
| legacy_max_candidates | 原字符串代码最多返回5个 |
| rrf_channels / rrf_constant / channel_window | 融合的检索渠道、公式常数60、每路前50个 |
| exact_label_promotion | 是否强行优先名称完全匹配；本实验关闭，使用纯RRF |
| target_kind | 本轮检索类候选；属性映射尚未纳入 |
| input_hashes / implementation_sha256 | 输入文件和实现代码的校验值，用于追溯版本 |
| split_by | 根据上下文ID确定开发与评估分组，前三成上下文为开发 |
| cross_split_labels | 两组重复出现的名称；因此不能声称是完全独立的留出评估 |
| limitations | 实验局限 |

### retrieval_comparison.json：59项三方案候选

| 字段 | 含义 |
|---|---|
| concept_id / label | 本地概念编号、名称 |
| semantic_role | 指标、主体、单位等角色 |
| context_id / split | 来源上下文、开发或评估分组 |
| evidence | 原概念证据及来源正文，包含source位置和quote原文 |
| target_kind | 本轮要求的候选建模类型class |
| methods.lexical / dense / rrf | 三种方案各自的有序候选列表 |
| iri / labels / definitions | 外部概念地址、名称、定义 |
| kinds / parents / domains / ranges | 类或属性、上位概念、定义域、值域 |
| source_files | 索引记录的本地本体来源路径，仅作来源信息 |
| lexical_score / dense_cosine | 字符串检索分数、向量余弦相似度；都不是正确概率 |
| rrf_score / channel_ranks | 融合分数及各渠道名次；名次从1开始，未进入某渠道前50则该渠道不贡献 |
| mapping_relation / review_status / reason | 旧候选可能自带的未审核状态及说明，不代表最终映射 |

RRF分数为各渠道 `1/(60+名次)` 之和。名称渠道本身与BM25都偏向字面匹配，可能压过语义渠道，因此融合不一定最好。

### reference_annotations.json：独立参考答案

外层 `index_sha256` 锁定FIBO索引，`items` 保存逐项标注。它含上述概念基本字段，但不把参考答案送进检索或模型审核。

| 字段 | 含义 |
|---|---|
| annotation_status | pending待标注；human_verified表示确实经人核对 |
| annotator | 实际核对者标识，不能将模型冒充人工 |
| reference_status | unreviewed未核对；match_available有合适映射；no_suitable_mapping无合适映射；uncertain无法确定 |
| expected_iris | 人工认为可接受的IRI；允许填未进入当前候选列表但经本体检查确认的概念 |
| expected_relations | 每个IRI允许的关系，例如 `{"某IRI":["broader_reference"]}` |
| rationale | 标注依据；必须检查原文、定义和建模角色 |
| scope | 标注用途，不代表接受OWL等价公理 |

不能因为模型拒绝了前10个候选，就标记整个FIBO没有合适概念。独立标注必须另行检查本体。当前均待人工确认，不输出虚假的准确率。

### lexical、dense、rrf子目录中的decisions.json：模型审核

外层 `review_origin` 表明是模型审核；`model` 是审核模型；`prompt_sha256` 是提示词版本；`retrieval_sha256` 锁定实际审核的候选文件，汇总时拒绝过期审核。`decisions` 是逐概念结果：

| 字段 | 含义 |
|---|---|
| concept_id | 审核哪个本地概念 |
| decision | select_reference选择引用；no_suitable_candidate当前候选不合适；uncertain不确定 |
| selected_iri | 被选中的候选；未选择则为null |
| mapping_relation | exact_reference含义和建模角色对应；broader_reference较宽概念；related_reference仅关联；type_assignment主体实例的类型归属 |
| rationale | 简短审核理由 |
| source_evidence_ids | 理由使用的原文证据位置；程序核对其是否存在 |

候选按IRI排列，模型看不到原检索分数。审核允许拒绝，程序拒绝捏造IRI、证据位置或把指标当主体进行类型断言。

### 各子目录中的schema.json、task.owl：候选本体

保留原Schema的类、属性、实例约束。更新词汇表的 `external_reference` 和 `review_decision`，另新增：

| 字段 | 含义 |
|---|---|
| vocabulary[].alignment.mapping_relation | 引用关系种类 |
| alignment.review_status | model_proposed_not_human_verified，模型提议尚未人工确认 |
| alignment.rationale / source_evidence_ids | 理由与依据 |
| alignment.logical_effect | annotation_only，当前只写注释 |
| status | candidate_model_reviewed_not_frozen，候选版尚未冻结 |
| unresolved | 未选择引用的概念及具体理由 |

`task.owl`导出这些结构和外部引用注释。JSON保留完整审核理由。**这些文件不能被解释成已完成通用本体自动发现或已采纳FIBO等价、子类公理。**

### quality_report.json、report_zh.md：汇总和逐项查看

| 字段 | 含义 |
|---|---|
| concept_count / all_reviews_complete | 总概念数、三种方案是否全部完成审核 |
| methods.*.concepts_with_candidates | 找到候选的概念数，不是正确映射数 |
| model_decisions / proposed_relations | 模型决策及关系的数量分布 |
| selected_namespaces | 区分FIBO概念和其导入依赖Commons中的概念；不能全部称为FIBO本体自身的概念 |
| quality_claim / limitations | 结果可解释范围 |
| quality_metrics.development / evaluation / all | 开发、评估及总体的参考标注指标 |
| human_verified / positive_cases / no_match_cases | 已人工确认、有合适映射、无合适映射的样本数 |
| recall_at_5 / recall_at_10 | 正确IRI是否进入前5/10；字符串方案不报Recall@10 |
| mapping_precision | 已接受提议中，IRI和关系都正确的比例 |
| mapping_recall | 有合适映射的参考项中，最终正确选中的比例 |
| false_accept_rate | 无合适映射的参考项中，被模型错误接受的比例 |
| null | 尚无可用参考或分母为0，不能当成0分 |

`report_zh.md`列出三方案的数量和每个概念的首位候选，以及RRF审核理由。`validation_report.json`保存输入哈希、结构保持和任务OWL的HermiT检查结果；推理范围是本地任务OWL，注释不会验证映射含义。

`cache/*.json`保存模型原始响应及调用记录，便于恢复和审计；不要把它当独立参考答案。

## 如何解读

先查看几个明显错配是否消失，再核对新增引用究竟是精确对应、较宽概念还是仅有关联。不能以映射数更多判断本体更好，也不能以HermiT通过判断金融语义正确。

这轮完成的是候选召回与词汇引用质量实验。通用类/关系/约束发现，以及正式逻辑映射对构图和问答的影响，仍是后续工作。
