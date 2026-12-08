# TAT-QA 验证集冻结评估

使用 TAT-QA 的 dev 划分。固定随机种子为 42，排除与训练划分重复的表格 UID 和完全相同的表格内容。从每类抽 3 个不同上下文，每份按数据集原顺序最多取 3 道题。正文与脚注根据人工标注的段落位置和段首格式区分，脚注分层属于启发式分类。样本共 9 份财报、20 道题。

两组共用同一次基于表格与段落的表格解释，以及同一套数值观测。表格组在执行前移除段落观测、文本关联、分解关系和观测的段落证据。表格＋文本组保留这些信息。本试验测量推理阶段可用文本证据与关系带来的变化。表格维度标签可能仍包含构图阶段由正文解释的信息，因此该对照保留文本辅助构图。

构图模型只接收原表和段落。问答模型只接收问题及图谱目录。样本分层使用数据集来源标签与段落位置，评分环节用标准答案。数字在比较前统一倍率，百分比允许 0.00005 的比例误差，文本按大小写、空格和句点作归一化。采用单答案匹配，未答视为未匹配。证据按实际参与执行的段落和数据集段落标注比较。表格操作数来源被记录，当前数据集文件没有逐格证据标注可用于统一打分。所有抽样题均有数据集参考答案，拒答是覆盖或能力诊断，不计作答对。

## 文件与字段

| 文件 | 用途 |
|---|---|
| scripts/evaluate_frozen.py | 固定样本和指纹、构建共享图谱、切换证据、运行规划及评分。 |
| scripts/diagnose_frozen.py | 按轨迹失败阶段归类，并附上同一财报的构图问题。 |
| outputs/frozen_dev/frozen_sample.json | 固定题目和配置校验，评估输入。 |
| outputs/frozen_dev/sources.jsonl | 构图输入，每行一份表和对应段落，没有题目或参考答案字段。 |
| outputs/frozen_dev/construction_profile.json | evaluation 列出要构图的上下文 ID。 |
| outputs/frozen_dev/interpretation、graphs | 模型表格解释和共享图谱。各字段沿用表格解释和脚注构图说明。 |
| outputs/frozen_dev/table_traces.jsonl、table_text_traces.jsonl | 两组各自的逐题执行轨迹。 |
| outputs/frozen_dev/evaluation.json | 两组结果、同题配对比较和构图结果。 |
| outputs/frozen_dev/failure_diagnostics.json | 一题一组的失败阶段和同一财报的构图问题线索。 |

frozen_sample.json 中 dataset_split、seed 是抽样划分与种子。dev_sha256、train_sha256 固定原始数据文件，code_sha256 按文件记录代码、配置、任务 schema 及依赖锁定表的哈希。eligible_contexts 是每种题型拥有符合条件题目的上下文数。sampling、score_policy 保存约定。questions 每项包含 question_id、context_id、stratum，分别指题目、财报上下文和题型分层。

轨迹沿用 question、plan、execution、failure、usage、finish_reason。plan 记录模型选择，execution 记录算子、操作数和答案，failure 的 stage、code 定位遇到的程序阻断。新增字段如下。

| 字段 | 含义 |
|---|---|
| question_id、context_id、stratum、arm | 题目、财报、抽样题型和执行组标识。 |
| used_table_cells、used_paragraphs | 实际参与计算或文本回答的单元格与段落 ID。 |
| gold_paragraphs | 数据集标注的参照段落 ID。 |
| paragraph_hit、paragraph_all | 是否命中至少一个及是否覆盖全部参照段落。无段落标注时为 null。 |
| graph_has_paragraph_amount、graph_has_text_links | 当前图谱是否存在任何段落金额、任何文本关联，用于排查覆盖。 |
| gold_answer、gold_scale、answer_match | 数据集参考答案、尺度和归一化答案是否匹配。 |

evaluation.json 中 sample_sha256 指向样本清单指纹，model 记录模型名，shared_text_assisted_table_interpretation 声明共享构图条件，contexts 记录构图结果。arms 中 overall 为整体，by_stratum 按题型列出题量、实际出答案数 answered、匹配数 answer_match、可评段落题数 paragraph_eligible、部分和全部覆盖数 paragraph_hit、paragraph_all。failure_stages、failure_codes 统计阻断原因，answered_mismatches 给出已回答但未匹配的题目。paired 将同一道题按 both_match、table_text_only、table_only、neither_matches 四种结果列出 ID。

failure_diagnostics.json 的 counts 统计按程序阶段归类的失败；items 每项记录 arm、question_id、context_id、stratum、classification、failure、construction_issue_counts、graph_has_paragraph_amount、graph_has_text_links。构图问题是财报级线索，无法直接证明某题缺少哪个单元格。执行产出了答案但不匹配时记为 answer_mismatch，语义原因需要看题目和所用证据。

## 复现

本轮表格组回答 9 道，表格＋文本组回答 10 道。两组都精确匹配 9/20，匹配的是同一批题。按题型，两组均为表格计算 3/8、表格加正文 4/6、表格加脚注 2/6。表格＋文本组显式命中参照段落 1/12。租赁负债排除项的回答包含标准答案所需信息，但返回了完整脚注句子，严格匹配分数保持为零。

9 份财报有 8 份成功构图，均未触发当前的脚注数值模板。另一份因模型将单独的 $ 解释为具体币种，未通过证据校验，影响 2 道题。每组有 5 道题被判为算子能力不足，涉及跨指标比例、占比和平均值，另有 3 道题在规划阶段报告信息不足。本轮样本较小，结果反映固定版本的覆盖。

已冻结的样本直接运行。

```powershell
python scripts/evaluate_frozen.py run
python scripts/diagnose_frozen.py
```

在新输出位置建立清单才运行 freeze。它使用独占创建，避免覆盖已完成的冻结清单。run 会核对样本来源和本地代码哈希。本次使用同一 API 配置并记录模型名，供应方后端版本和输出一致性由服务端控制。

