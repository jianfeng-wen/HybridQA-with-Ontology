# 同期间实际值与目标值比较

本轮修复的是执行阶段。上一轮恢复了现金生成题的两条金额观测，冻结算子随后因实际值与目标值的类别不同，返回 `incompatible_category`。候选算子复用冻结算子定位数据和校验常规条件，然后对带原表证据的同期间实际与目标金额差额作进一步判断。

## 放行条件

- 问句请求比较实际与目标的金额差。候选规则核对同一表格行、相同指标、年份、计量单位、主体、作用域、币种及数量级。
- 从两列的原始表头分别验证 `2019 actual` 和 `2019 target` 这样的年份与角色。各自的图谱分类应与原始表头对应。标题与数据之间若跨过无法验证的区域，继续拒绝。
- 核对原表数值经倍率换算后与图谱数值一致。默认按计划中的操作数顺序做减法，问句明确写出 actual minus target 或 target minus actual 时，同时校验顺序。
- 计算轨迹保存原表表头、行名和金额的证据。候选范围为同一年度、原表表头可定位的实际与目标货币金额。

## 验证

- 使用上一轮恢复金额后的图谱，现金生成题从拒答转为 `296,400,000 − 285,000,000 = 11,400,000 GBP`。复用原计划和实时重新规划均与原答案标注匹配。
- 3 道自拟受控题验证负差额、反向减法和零差额。原执行器均未返回答案，候选均通过。自拟样本使用结构可核对的表格和固定解释，Agent 按照原表观测重新规划。
- 同一张真实表的营业利润比值回放产生相同的原始轨迹和数值 `1.025897…`。项目严格评分仍将该结果和标注 `1.03` 记为未匹配。
- 跨年、不同作用域、列角色不对、原表数值不一致和顺序错误均有明确拒绝用例。本轮结果是定向回放，正式测试成绩继续引用原报告。

## 文件和字段

| 文件 | 用途与字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/kpi_comparison.py` | 同期间 KPI 差额的限制条件、规划补充提示和执行逻辑。 |
| `scripts/evaluate_kpi_revision.py` | 从上一轮复用真实图谱和计划，执行原计划与重新规划的对照，另跑 3 道受控题。 |
| `tests/test_kpi_comparison.py` | 检查有符号差额、证据链、不同年份或范围、源金额不一致、顺序以及原比例算子。 |
| `outputs/kpi_revision/report.json` | `test_replay` 汇总真实题的回放，`ratio_control` 核对比值轨迹，`controlled_cases` 汇总受控题。 |
| `outputs/kpi_revision/test_replay.json` | `before` 保存上一轮失败轨迹，`same_plan_execution` 是复用旧计划的计算，`new_plan_trace` 是重新规划的全过程。 |
| `outputs/kpi_revision/controlled_replay.jsonl` | `expected_roles`、`expected_value` 是预期角色顺序和结果，`before`、`after` 保存原执行器和候选执行器轨迹，`passed` 记录结果。 |
| `outputs/kpi_revision/controlled_source.json`、`controlled_observations.json` | 自拟源表及其构建得到的图谱观测，供独立回放。 |

执行步骤中的 `roles` 说明两个操作数各自是实际值还是目标值，`year` 是共同年份，`values` 是归一化金额，`signed_value` 是带符号差额，`evidence` 保存原文及来源 ID。候选步骤被阻断时，轨迹的 `comparison.reason` 记录进一步核对失败的原因。

