# 独立样本上的模块对照

从 TAT-QA 官方 `test_gold` 划分锁定 26 道题，来自 16 张此前未用于本项目试验的表。排除与训练集、开发集以及已用测试上下文完全重复的表格。14 道为按问句和源报告特征选定的专项题，12 道是以种子 121 抽取的普通查表和计算对照。同一模型、同一次表格解释用于四组。段落组和复核组复用上一组已有的规划和答案，仅在各自的门槛条件下增加步骤。标注在录完预测后读取。

| 组别 | 严格匹配 | 有答案 | 表格证据命中 | 段落证据命中 |
| --- | ---: | ---: | ---: | ---: |
| 冻结版 | 11/26 | 15/26 | 8/15 | 2/11 |
| 整合算术版 | 12/26 | 16/26 | 9/15 | 2/11 |
| 加段落入口 | 17/26 | 21/26 | 9/15 | 7/11 |
| 再加金额复核 | 19/26 | 21/26 | 9/15 | 9/11 |

- 相邻两组分别新增 1、5、2 个严格匹配，均未观察到原本正确的题变为错误。普通查表始终为 3/6，普通计算由 2/6 到 3/6。专项样本特意覆盖特定失效方式。
- 16 份表格解释全部通过。整合版恢复 21 条金额观测。这批表未触发自动新增营收合计关系。恢复倍率后，递延收入百分比变化题从无法构图取数到正确的 2.25%。
- 段落入口补答 5 道，其中 3 道是折旧费用。复核触发 10 次，8 次保留、2 次替换并答对。替换涉及计入其他应付款的政府补助 100 万，以及英国设施的资本化金额 3,120 万。
- 原文核对另记录了金额摘录边界、合计列与等级列绑定不清、错误操作数、以及标准推导把破折号当作零等情况。原文支持的较长摘录仍按原严格规则计分。证据命中表示原文位置与标注重合。

## 文件与字段

| 文件 | 用途与主要字段 |
| --- | --- |
| `scripts/prepare_modular_evaluation.py`、`scripts/evaluate_modular.py` | 固定抽样、构建公共解释、记录四组预测、离线评分。运行后辅助参数 `score` 可对已有预测重评分。 |
| `outputs/modular_evaluation/sample.json` | `protocol` 记录比较和计分规则，`seed` 为对照抽样种子，`stratum` 标明样本组。 |
| `outputs/modular_evaluation/run_manifest.json` | 固定样本、源数据、发布清单、候选实现和评分代码指纹。 |
| `outputs/modular_evaluation/report.json` | `overall`、`targeted`、`controls` 汇总各组，`transitions` 列逐级正确与错误变化，`review` 记录金额复核触发及结果。 |
| `outputs/modular_evaluation/predictions.jsonl` | `traces` 是各组的原始规划、执行和失败轨迹，`graph_cells` 记录构图后可用的单元格。 |
| `outputs/modular_evaluation/evidence_audit.jsonl` | 每道题的标注、回答、位置命中。 `cells_in_graph` 是建成观测的标注单元格，`operand_cells` 是实际计算位置，`paragraph_excerpts` 保存采用的原文。 |
| `outputs/modular_evaluation/source_audit_notes.json` | 选定案例的人工原文核对。`finding` 区分恢复范围、摘录边界、错误操作数和构图歧义，`table_locations`、`paragraph_locations` 指向证据。 |
| `outputs/modular_evaluation/sources.jsonl`、`source_profile.json`、`interpretation/` | 原始表格和段落、用于解释的上下文清单和模型结构解释。 |

