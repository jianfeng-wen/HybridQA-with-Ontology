# 跨年表格的逐列期间绑定

候选版 v10 在构图时检查现有期间是否跨多个明确的实际年份列。它要求同一排表头各列有唯一年份，并要求原期间证据能证明共同的年度表头或多个列头。字段可带数字脚注。新绑定同时保留该列原文与可确认的共享表头。已绑定的特定年份发生冲突时保留记录供诊断。同比、变动、调整和亚年度列保留原绑定。修复之后再检查同比元数据。

## 验证

原五年财务摘要复用同一份表格解释，48 条金额观测从一个共享期间改为各自列的期间。观测数值、单位和其他维度不变。使用修复前固定的 Top-8 候选时，新路径比较了五笔净利润并返回 2017，引用列头 `2017 (3)`，正常 v10 入口单独验证通过。

新表按已留档的上下文 ID 和完整表内容查重，题目与证据先于构图固定。首张脚注表在两轮解释中因正文引文未通过校验。记录保留，并追加两张表，最终五张新表中四张成功构图。四张成功表的六道题有五道答案及证据符合预期，两组一致。另一只脚注表两年分别是原报范围与重分类范围，所以期间绑定正确而比较弃答。两道金额查找题维持正确。同列变动保护在实际存在的四个观测上验证通过，未构建的变化值在报告中单独标记。

四张新表的实际年度绑定在原构图中已正确。为检查真实布局下能否修复同类错误，另外用三张新表的源证据构造共享期间维度，驱动同一绑定规则。三张表合计恢复 24 条观测的期间，8 个预设坐标全部正确，含实际值和同比并排的表保留变动观测。这个受控试验用于验证规则触发，与自然样本保留分开报告。

## 文件和字段

| 文件 | 用途与字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/annual_period_bindings.py` | 绑定规则。事件的 `old_period_ids`、`new_period_id`、`year`、`evidence` 记录变更，`status` 和 `reason` 记录保留或修复。 |
| `src/fibo_hybridqa/candidate/period_binding_runtime.py` | v10 入口，先执行年度绑定，再核对报告变动。复用金额解析修复版发布清单。 |
| `configs/period_binding_validation.json`、`configs/period_binding_supplement.json` | 原始新样本和补充样本。 `checks` 是金额位置与期望年份，`protected` 是变动或调整位置，`cases` 定义问法与参考答案。 |
| `scripts/evaluate_period_bindings.py` | `prepare` 生成共享解释，`evaluate` 回放构图、比较固定候选上的答题，并执行受控合并试验。 |
| `outputs/period_binding/report.json` | `tables` 保存原解释状态、观测数、期间核验与比较列保护。 `primary_case` 保存原题的答案、五个计算位置和引证，`controlled_merges` 保存人为合并期间后的恢复计数。 |
| `outputs/period_binding/comparison_graphs.json` | 每张参与复跑的表的 `baseline`、`candidate` 和 `events` 分别保存修复前图谱、修复后图谱、重绑日志。 |
| `outputs/period_binding/traces.jsonl` | `candidate_cells` 是两组共用候选位置，`operand_cells` 是实际参与计算的观测，`citations` 是核验后的原文坐标。 |
| `outputs/period_binding/retry_interpretation/summary.json` | 保存脚注表重试的引文校验结果。 `validation_detail` 记录未通过的原文引用。 |

在当前 Conda 环境中执行 `python scripts/evaluate_period_bindings.py prepare` 和 `python scripts/evaluate_period_bindings.py evaluate` 可复跑。问答评估会调用已配置的模型。
