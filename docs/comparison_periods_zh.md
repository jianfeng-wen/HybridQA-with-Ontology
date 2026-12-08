# 比较列的比较期与基期

候选图谱为原表已经披露的差额和变化率增加 `comparison_periods` 元数据。其 `comparison` 为比较期，`base` 为基期。普通年度金额沿用原期间绑定。比较数据也保留原数值与既有绑定，额外字段单独表示两个有方向的端点。

## 识别规则

- 首选原表显式顺序，如 2019 vs. 2018、2019 over 2018 或 from 2018 to 2019。连续的绝对差额和百分比变化列可共享原表合并表头，轨迹保留表头原文。
- 只写 Variance 或 Change 时，检查同一行的年度金额及证据。年度必须相邻，单位、主体、类别和范围兼容。用表内金额差或按原披露精度计算的增长率复核，只有唯一一对金额能对上时才确立期间。
- 恒定口径列使用独立的 `basis`。表内报告口径的金额计算即使碰巧相等，也不能确认恒定口径的期间。缺少明确顺序、未观察到基期金额或多组金额都能复算时，审计保留 `unresolved`。只有显式表头而缺少复算依据时，仍可保存原文明确的两个端点，`value_reconciled` 如实记录。
- 以百分点为单位的变化保留为独立列角色。本轮没有扩展百分点计算。新增数据保存在候选观测 JSON 及构图审计中。

## 验证

| 用例 | 结果 |
| --- | --- |
| 研发费用 r2c1，6,577 million | 2019 财年普通金额 |
| r2c4，245 million | 绝对差额。比较期为 2019-07-27 对应财年，基期为 2018-07-28 对应财年。 |
| r2c5，4% | 百分比变化，复算值按原表显示的整数百分比舍入；两期与绝对差额相同。 |
| 服务收入表的 2019 vs. 2018 | 显式表头适用于相邻的差额和百分比变化列。 |
| 联营收益表的普通 Change | 同一行复算确定 2018 对 2017；原年度金额缺失的行保留待核验。 |
| 只写并列年份的研发变化表 | 保存并列年份和表头，方向留待核验。 |
| 无明确顺序的恒定口径列 | 保留 constant 基础，方向留待核验。 |

旧审计中 4 个和新增 4 张表上 8 个专项核查全部通过。10 张表的 167 条已构建观测保持原有内容。43 条比较列观测中 21 条关联到了有方向的期间，22 条待核验。21 条里有 7 条按显式表头绑定，14 条通过可复算金额绑定。这里的计数面向建设阶段的验证小样本。

## 文件和字段

| 文件 | 用途 |
| --- | --- |
| `src/fibo_hybridqa/candidate/comparison_periods.py`、`comparison_period_runtime.py` | 识别比较列、核验时期及金额，根据原表生成附加元数据。 |
| `scripts/prepare_comparison_periods.py`、`scripts/evaluate_comparison_periods.py` | 准备 4 张新源表，逐列审计并运行专项验收。 |
| `tests/test_comparison_periods.py` | 覆盖绝对差额、变化率、重复可行解、缺失基期与无序表头。 |
| `outputs/comparison_periods/column_audit.jsonl` | 每个表列一条审计。`column` 是零基列号，`records` 含各单元格的期间及证据。 |
| `outputs/comparison_periods/checks.jsonl`、`report.json` | `expected_kind`、`expected_years` 记录预期角色与按比较期、基期排列的年份。报告汇总绑定方式及待核验原因。 |
| `outputs/comparison_periods/graphs/*.json` | 候选图。`comparison_periods.kind` 表示差额或变化率等类型，`basis` 表示比较口径，`operand_cells` 是金额复算所用坐标，`evidence` 是原文凭据。 |
| `outputs/comparison_periods/sources.jsonl`、`source_profile.json`、`interpretation/`、`construction.json` | 新表源数据、构图输入清单、结构解释与图谱构建结果。 |

原表入口为 `python -m fibo_hybridqa.candidate.comparison_period_runtime`，调用参数与之前的候选入口相同。

