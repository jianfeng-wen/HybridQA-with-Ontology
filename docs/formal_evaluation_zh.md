# 冻结版独立评估

本轮使用 TAT-QA 的 `test_gold` 划分。选题前排除了与训练集、开发集表格 UID 或表格内容完全相同的上下文。主评估以种子 42 固定抽样，覆盖表格查找、表格计算、纯文本、表格与正文、表格与疑似脚注五组，每组 8 题、4 张表。疑似脚注按数据标注的相关段落和段首形式判定。另选 6 道原始题做专项对照，主评估统计使用 40 道题。

## 结果

| 主评估分组 | 直接读取原始表格和文本 | 冻结版自动图谱 |
| --- | ---: | ---: |
| 表格查找 | 7/8 | 7/8 |
| 表格计算 | 5/8 | 1/8 |
| 纯文本 | 2/8 | 1/8 |
| 表格与正文 | 5/8 | 6/8 |
| 表格与疑似脚注 | 4/8 | 3/8 |
| 合计 | 23/40 | 18/40 |

- 两组使用同一个模型配置。直接组将原始表格和段落交给模型。冻结组先从源内容建图，规划器读取图谱目录，然后调用算子或已验证函数。40 题中直接组输出 40 个答案，冻结组输出 23 个。同题对照中，冻结版独对 2 题，直接组独对 7 题。
- 25 个源上下文均完成结构解释和图谱导出，其中 24 个有观测节点。一个表生成了空观测图，影响两道主评估纯文本题。
- 主评估中，标有表格坐标的 27 题，直接组和冻结组分别命中 24 和 16 题。标有段落坐标的 13 题，分别命中 12 和 4 题。命中统计包含失败轨迹中已经定位的证据。引用验证检查原文坐标及引文，段落命中比较段落级位置。
- FIBO 专项 3 道题固定观测候选上限为 8，两组均使用本地标签和原文证据。启用 FIBO 后没有出现正向加分，排名、候选集合以及标注单元格的覆盖均相同。两组都找到了相应单元格，随后在部分与总计的关系校验处失败。这组题未观察到召回产生变化的情形。
- 关系专项中，3 张表通过工程侧核对，增加了 6 条带原文和求和校验的关系。对应 4 道题由 0/4 变成 4/4。另一个上下文的单元格带多个分类轴，当前审核规则未能接纳，结果中记录了拒绝原因。通过的 4 题都有有效数据引用，其中 3 题的关系轨迹还带有空总计标签，评分将空引文记为无效。
- 自定义严格匹配将数值按数量级归一，百分数按比率比较，并对文本和列表做归一化匹配。合理的文字简写或与标注小数位不同的结果也可能记为未匹配。本轮分数使用项目口径，样本规模和专项选题方式限制了可外推范围。

## 文件与字段

| 文件 | 用途与主要字段 |
| --- | --- |
| `sample.json` | 实验协议。 `seed` 是抽样种子，`dataset_sha256` 和 `release_id` 固定数据和冻结版本，`score_policy` 说明评分、抽样和实验组。 `questions` 记录题目 ID、上下文 ID、分层 `stratum` 和专项标签 `probes`。 |
| `sources.jsonl`、`questions.jsonl`、`source_profile.json` | 分别保存原表单元格与原段落、原始题目和相应上下文 ID、用于建图的上下文清单 `evaluation`。 |
| `construction.json`、`interpretation/`、`graphs/` | 保存建图批次状态、结构解释和导出的图。每份图有 `observations.json`、`issues.json`、`graph.ttl`，分别记录观测与关系、构建问题和 RDF 序列化。 `graphs/summary.json` 的 `built_observations` 是构建的观测数。 |
| `control_audit.json` | `references` 记录维度到 FIBO IRI 的引用及原文锚点。 `partition_reviews` 记录核对的总计行、明细行、列和是否通过。 `reviewed_graphs` 是通过核对的增强图路径与摘要。 |
| `direct_predictions.jsonl`、`frozen_auto_predictions.jsonl`、`controls_predictions.jsonl` | 三份推理原始记录。 `arm` 表示实验组，`answer`、`citations`、`failure` 分别存答案、引用和失败信息。冻结组的 `trace` 记录规划及算子运行。FIBO 专项的 `ranking` 记录各候选的文本分和本体加分。 |
| `scored_predictions.jsonl` | 评分后的逐题记录。 `reference` 是标准答案及标签，`correct` 为严格匹配结果，`valid_locations`、`invalid_citations` 分别是核验通过的坐标和未通过的引文，`table_hits`、`paragraph_hits` 是命中的标注位置。 |
| `report.json` | 汇总总体成绩、题型、证据覆盖、专项同题对照和图谱覆盖。 `improved` 和 `regressed` 分别统计从错误变正确、从正确变错误的对照题数。 |
| `judge_queue.jsonl` | 22 道冻结版未匹配题的诊断入口。 `failure` 定位失败阶段和代码，`baseline_correct` 表示直接组是否答对，`used_locations` 与 `gold_locations` 支持回放，`suggested_check` 给出待核查事项。 |

`scripts/prepare_formal_evaluation.py` 抽样并构图，`scripts/run_formal_evaluation.py` 运行实验组，`scripts/audit_formal_controls.py` 核查和冻结专项输入，`scripts/score_formal_evaluation.py` 使用已经落盘的预测进行离线评分。分数复核可以单独运行评分脚本，无需再次访问模型。

