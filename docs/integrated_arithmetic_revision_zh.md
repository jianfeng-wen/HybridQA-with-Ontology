# 整合候选版的端到端验证

候选版从原始表格和段落开始，依次完成表格解释、货币倍率核验、营收合计关系核验、Agent 规划和执行。在适用条件下支持年度营收求和以及同期间实际值与目标值差额。占比走现有已验证的注册函数，普通查找、比值与其他原算子沿用冻结版路径。有同图指纹匹配的已审核 FIBO 引用时，仍按冻结版的规则使用。

## 使用

在项目根目录使用已有 Conda 环境执行以下命令。输入是包含 `context_id`、`table`、`paragraphs` 的源文件。模块调用从结构解释开始，返回 JSON 轨迹。

```powershell
python -m fibo_hybridqa.candidate.runtime --release outputs/frozen_runtime/release.json --source outputs/integrated_revision/cash_generation_source.json --question "What was the difference between the 2019 actual group cash generation compared with the 2019 target group cash generation?"
```

原表验收中，候选构图用 `£m` 的原文证据恢复 8 条观测，核对实际与目标列和统计口径，得到 11,400,000 GBP。候选版使用单独入口和输出目录，仍以原发布清单校验其冻结依赖。

## 对照

| 评估 | 冻结版严格匹配 | 候选版严格匹配 |
| --- | ---: | ---: |
| 新抽取开发集表格计算 | 5/6 | 5/6 |
| 新抽取开发集表格查找 | 5/6 | 5/6 |
| 新抽取开发集表格与文本 | 5/6 | 5/6 |
| 新抽取开发集纯文本 | 0/6 | 0/6 |
| 开发集小计 | 15/24 | 15/24 |
| 已诊断测试集计算题回放 | 1/8 | 5/8 |

- 开发集使用种子 57，从未出现在既有构图和抽样文件的上下文抽取 12 张表、每表 2 道题，排除与训练集完全相同的表格。这批表未触发金额倍率恢复或营收合计关系新增，主要验证其他题型未退化。
- 开发集样本没有单元格坐标标注。12 道题有标注的相关段落，两版都没有在最终执行证据中命中这些段落。纯文本题的失败集中在观测难以定位、规划目录缺失相关信息及缺乏直接文本链接。
- 8 道已诊断的计算题中，候选版有 7 道召回全部标注单元格并作为操作数使用，冻结版是 4 道。冻结版对照来自已存轨迹，候选组重新规划。这组用于定向回归。
- 主结果采用现有严格评分。额外计算按标注精度匹配，仅对有小数标注的标量计算题在同一数量级下作四舍五入。旧题回放中，候选版从严格 5/8 增至按精度 6/8，新增匹配对应营业利润比值 1.025897… 和标注 1.03。正式 40 题报告继续引用原测试产物。

## 产物和字段

| 文件 | 用途与主要字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/runtime.py` | 统一入口，编排结构解释、构图修复、召回、规划与执行。 |
| `scripts/prepare_integrated_revision.py`、`scripts/evaluate_integrated_revision.py` | 锁定开发集样本并构图，与原版做逐题对照并评分。 |
| `tests/test_integrated_revision.py` | 从表格解释记录验证货币倍率修复、自动合计关系和两类计算能在同一个入口串联。 |
| `outputs/integrated_revision/dev_sample.json` | 种子、源数据指纹、评分口径、题目及其分组。 |
| `outputs/integrated_revision/raw_source_smoke.json` | 从真实原表发起的全链路轨迹。`construction.unit_events` 是倍率恢复审计，`execution.steps` 是取数和计算过程。 |
| `outputs/integrated_revision/dev_replay.jsonl`、`test_arithmetic_replay.jsonl` | 两组逐题执行轨迹。`cells_in_graph` 是已构建的标注单元格，`operand_cells` 是实际操作数位置，`table_evidence_hits`、`paragraph_evidence_hits` 是原文核对后的标注位置命中。 |
| `outputs/integrated_revision/report.json` | 记录构图覆盖、原表验收、题型成绩和回放结果。`precision_only_matches` 只列出按精度通过而严格未通过的题。 |
| `outputs/integrated_revision/construction_audit.jsonl`、`graphs/` | 每张开发集表的建图审计及候选图。审计记录前后观测数、倍率事件与新增合计关系的证据。 |
| `outputs/integrated_revision/sources.jsonl`、`source_profile.json`、`interpretation/` | 建图使用的原表和段落、选中上下文清单、表格结构解释。 |

