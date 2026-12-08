# ReAct 补检恢复与阈值计数

候选版 v12 处理两种能靠补检解决的问题。期间比较缺候选时返回缺少的期间、观测位置及可复用的选择条件。阈值计数缺候选时返回同列缺少的位置。恢复期间模型可以按位置补检，也可以重新检索或弃答。补齐前重复提交计算会被拒绝。补齐后原计算可以重试。全图缺少原表中的有效观测时，工具报告构图缺口并不给计数。

阈值工具面向报告中的单列相对变动率，支持小于、不超过、大于、至少四种比较。程序用问句约束比较符和百分比阈值，以 Decimal 比较归一化数值，检查报告范围的期间和单位。行名以 Total、Subtotal 或明确的同义标签开头时从明细中排除。工具检查需要比较的原表行是否有对应观测，同时记录全部参与比较的单元格和命中行名。含多个候选变动列、口径不一致或期间无法核验时会拒绝计数。

Bell Wireless 新表的百分比观测已存在，但旧图谱未验证比较方向。工具使用与期间维度绑定的原文 `in 2019, compared to 2018`、原表年份表头和逐行原始金额交叉计算，核对报告里的同比值。这个验证只确定同比及其方向，不创建金额观测。

## 结果

| 案例 | 结果 |
| --- | --- |
| Cubic 原题 | 27%、28%、51% 三笔都参与比较，低于 50% 有 2 项 |
| Cubic 初始候选人为截成 1 条 | 执行提示缺两条后补检，重新计数得 2 并引用三笔证据 |
| Bell Wireless 新表 | 低于 50% 得 3 项，不超过 50% 得 4 项，三条合计行排除 |
| 旧净利润压力题 | 比较告知缺三年后按坐标补齐，重算得 2017 |
| 旧营业利润均值、财年截止日、金额查找 | 三题正确且证据齐全 |

8 道模型执行用例均答对且引证齐全。Cubic 与净利润两道裁剪题都产生了明确的失败后补检轨迹。负增长与零命中在受控测试中验证。Bell 的构图缺项与检索缺项通过移除同一条观测的两种方式验证，均返回失败并保留具体坐标。该结果是定向验收。

## 新增文件

| 文件 | 用途与字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/threshold_count.py` | 检查和执行明细同比阈值计数。 `evaluated_rows` 记录原表坐标、归一化值、行名、是否命中；`excluded_rows` 记录合计；`period_reconciliation_locations` 记录用来验证同比方向的额外源证据。 |
| `src/fibo_hybridqa/candidate/threshold_react_runtime.py` | v12 入口，启用缺项恢复和计数，复用 v10 构图及现有发布清单。 |
| `configs/threshold_count_validation.json` | 新表、预先固定的问句、比较符 `operator` 和百分比值 `threshold_percent`。 |
| `scripts/evaluate_react_threshold.py` | `prepare` 只用原表和文本构图，`evaluate` 执行新旧定向题和缺项控制。 |
| `outputs/react_threshold/manifest.json`、`evaluation_manifest.json` | 样本与评估清单。 `jobs` 固定答案、证据和预算，`graphs_sha256` 锁定共用图谱。 |
| `outputs/react_threshold/traces.jsonl` | `trajectory.events` 记录每轮行动和观察。 `required_recovery` 是未补齐的信息，`suggested_action` 是可执行的补检调用，`final_result_id` 指向采用的工具结果。 |
| `outputs/react_threshold/report.json` | `v11_archived` 为同题保存的旧结果，`v12` 为这次结果。 `recovered_after_failure` 标记缺项、补检和作答均出现的用例，`missing_controls` 记录两种缺项故障。 |

使用当前 Conda 环境执行 `python scripts/evaluate_react_threshold.py prepare` 和 `python scripts/evaluate_react_threshold.py evaluate` 可复跑。评估需要模型调用，重复调用可能得到不同轨迹。
