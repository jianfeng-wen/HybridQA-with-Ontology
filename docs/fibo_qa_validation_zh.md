# 未参与映射设计的财报上验证 FIBO 检索

从 TAT-QA dev 划分挑选 4 份新的工作资本、存货、无形资产和分部资产财报。从原文编写 12 题，每类 4 道，覆盖上位描述、表头原名和容易混淆的合计或类别。财报未用于前几轮提示词与映射设计，本轮映射和题目由工程核对，属于小样本人工构造评估。题目和参考值在问答前固定，映射审核以表头、段落和本体定义为依据。规划器的输入没有参考答案或期望的证据位置。

两个实验组使用同一共享图谱、同一 Top-4、同一规划提示、算子和答题原文。基线排序使用本地标签和证据。证据包括维度引用的原表文字以及直接关联的正文或脚注，权重为 0.35。增强组再加入审核映射的术语标签与定义加分。已有证据匹配词不重复作本体加分。仍使用之前的限制，单个宽泛定义词本身没有加分，多条映射使用最大加分。实验使用单次模型问答输出。

无形资产表首轮解释缺少使用寿命的单位类型。恢复时明确年数为计数且倍率为 1，随后只重跑该表。源表无明确日期时，允许有原文支持的收购期间标签。两组使用同一恢复图谱。

## 文件用途

| 文件 | 用途 |
|---|---|
| configs/fibo_qa_validation_cases.json | 固定题目、分组、单位已归一的参考答案和原文位置。 |
| configs/fibo_qa_validation_mappings.json | 与问答配置分开的财报概念审核。 |
| src/fibo_hybridqa/observation_retrieval.py | 为排序增加可选的共有原文证据计分。 |
| scripts/prepare_fibo_validation.py | 从固定 dev 源文件准备表格和段落，并构图。 |
| scripts/evaluate_fibo_validation.py | 生成审核报告、冻结指纹、运行两组并诊断。 |
| tests/test_observation_retrieval.py | 新增证据来源及避免重复加分的核验。 |
| outputs/fibo_qa_validation/sources.jsonl、construction_profile.json | 构图输入与上下文名单，每行源数据含 context_id、table、paragraphs；profile 的 evaluation 列出上下文 ID。 |
| outputs/fibo_qa_validation/interpretation、graphs | 模型解释和构图产物，字段沿用现有说明。 |
| outputs/fibo_qa_validation/construction_recovery.json | initial_failures 保存初次问题，retried_contexts 列出重跑财报，prompt_addition 记录恢复提示。 |
| outputs/fibo_qa_validation/sample_manifest.json | 记录样本和图谱指纹。 |
| outputs/fibo_qa_validation/mapping_review.json | 把工程审核关联到真实维度、FIBO 和原文。 |
| outputs/fibo_qa_validation/traces.jsonl | 逐题逐组的候选、计划、执行与对照。 |
| outputs/fibo_qa_validation/evaluation.json | 两组按题型的分数及逐题对照。 |
| outputs/fibo_qa_validation/failure_diagnostics.json | 未按固定参考完成的题，以及另行核验的替代证据。 |

## 字段

- 题目配置的 top_k 是候选上限，tables 对应源上下文，cases 每项含 id、group、table、question、cells、可选 paragraphs、kind（numeric、text 或 list）和 answer。单元格坐标从 0 开始，p2 表示原段落数组的第 3 项。
- 映射配置的 table、label 定位本地财报和名称，term 是本地索引中可唯一匹配的 IRI 后缀，anchors 为原表和原段落短位置，purpose 为参考用途，reason 说明审核依据。报告的 review_level 记录审核级别；items 增加 status、完整 iri、labels、definitions、dimension_id、context_id、evidence 和 review_origin。未批准项保留原因及原文。
- 清单的 split、top_k、tables、question_ids 固定数据范围，case_sha256、mappings_sha256、ontology_sha256、graph_sha256、planner_prompt_sha256 固定题目、审核、索引、观测及提示版本。
- 轨迹的 case_id、arm、group 标识运行。plan、execution、failure、usage 等沿用问答轨迹。candidates 中的 evidence_score 与 evidence_matches 分别是共有原文得分及匹配词；label_score、fibo_boost、reference_matches、score 是本地标签分、增量本体分、加分依据和总分。
- reference_cells、reference_ranks、full_graph_coverage、all_reference_recalled 分别为固定参考单元格、其在前四的位置、全图是否含全部参考和前四是否含全部参考。selected_cells 与 evidence_match 保存实际取数及其对固定参考的集合匹配。reference_paragraphs、used_paragraphs、paragraph_hit 核对所用段落。reference_answer、reference_kind、answer_match 按题型核对答案，允许指定的文本片段包含匹配。diagnosis 优先记录构图、召回、算子、规划选择、段落和执行阶段问题。
- 汇总 model、top_k 记录运行条件。groups 的 overall、by_group 汇总 questions、full_graph_coverage、all_reference_recalled、recalled_reference_cells、reference_cells、evidence_match、answer_match、paragraph_hit、paragraph_eligible、diagnoses。paired 保存两组逐题核心指标，candidate_set_changed 表示前四成员是否变化，boost_applied 表示增强组是否有加分。
- 失败诊断每项保留 case_id、arm、diagnosis、reference_cells、selected_cells、answer_match、failure。alternate_evidence 是事后核验的替代证据链，status 记录核验时点，operation、cells、reference_total_cell、source_values_millions、evidence 保存算子、明细单元格、合计单元格、原报百万金额及支持原文。固定参考分数保持原口径。

## 结果

两组分别召回 11/14、12/14 个参考单元格。完整召回均为 10/12 题，固定参考证据匹配均为 10/12，答案从 9/12 提升到 10/12。分部资产题的增强组使用 Food Care 和 Product Care 两条明细求和，结果与固定参考合计一致。无形资产明细从召回 1/3 到 2/3，仍缺一项，当前算子也缺少类别加金额列表输出。准备鸡肉的观测从第 3 位升至第 1 位，两组均答对。无形资产使用寿命题两组都找到了正确单元格，但规划选择了文本而未读取数字。两组唯一有标注段落的题都命中。该结果来自选定财报的自拟题；替代证据核验在运行后完成，未重新计入固定参考证据分。

```powershell
python scripts/prepare_fibo_validation.py
python scripts/evaluate_fibo_validation.py
python -m pytest -q
```

