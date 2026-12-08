# 保留公允价值列角色

表格解释已经识别了原表中的 Level 1、Level 2、Level 3 和 Total Fair Value，但原查询的 category 只有一个取值。选择货币市场基金作为资产类别后，两个有相同指标、期间、口径的观测依然同时匹配，产生歧义。

候选构图从原表中识别唯一的完整公允价值层级表头，给各观测绑定独立的 `column_role_id`。列角色携带组件层级或总额分类及原表头证据。原有资产类别、指标、期间、主体、经常性计量范围和数值继续用于查询。完整表头中的简写 Total 需要源段落明确给出公允价值层级语境；长表头如 Significant Other Observable Inputs (Level 2) 则取括号里的明确层级。

如果问题只明确请求一个公允价值列，候选版先选择对应的列，再让 Agent 选资产、年份和其他条件。列没有构成数值观测时返回 `no_observation_for_column_role`。比较多个层级或问定义时继续走已有路径。本轮列角色写入独立候选 JSON 图谱。

## 坐标验收

| 财报和问题 | 实际选择 |
| --- | --- |
| 货币市场基金 2019 总公允价值 | r4c4 |
| 货币市场基金 2019 Level 1 | r4c1 |
| 货币市场基金 2018 总公允价值 | r7c4 |
| 货币市场基金 2018 Level 1 | r7c1 |
| 开发集货币市场基金 2019 总额 / Level 2 | r3c4 / r3c2 |
| 开发集货币市场基金 2019 Level 1 | 原表为破折号，拒绝用相邻列代填 |
| 独立测试表 FVPL 2019 Level 1 / 总额 | r3c1 / r3c4 |

三个表共 9 个专项用例，通过坐标和原始引文检查。三道为原测试问题，其余是用于核对原表列的自拟题或缺失对照。原 TAT-QA 标注在 2019 和 2018 的两道总公允价值题上均指向同值的 Level 1 单元格。本轮从原始表头另记语义验收坐标，保留原标注及正式评估数值。独立测试表的构图首次因引文校验失败，重试获得有效解释。

由原表复现：

```powershell
python -m fibo_hybridqa.candidate.column_runtime --release outputs/frozen_runtime/release.json --source outputs/fair_value_columns/source_smoke.json --question "What is the total fair value of money market funds as at June 30, 2019?"
```

## 文件和字段

| 文件 | 用途 |
| --- | --- |
| `src/fibo_hybridqa/candidate/fair_value_columns.py`、`column_runtime.py` | 从原表构建角色、按角色限制候选和连接原表问答入口。 |
| `scripts/prepare_fair_value_columns.py`、`scripts/evaluate_fair_value_columns.py` | 准备两个新源表，逐题验证原表坐标、角色和金额引文。 |
| `tests/test_fair_value_columns.py` | 覆盖同值不同列、缺失金额、同时请求多个角色和缺少公允价值语境。 |
| `outputs/fair_value_columns/graphs/*/observations.json` | 记录列角色 `column_roles` 和观测的 `column_role_id`。每个角色的 `code` 指明层级或总额，`kind` 是类别，`header` 保存原始表头坐标及引文。 |
| `outputs/fair_value_columns/graphs/*/column_audit.json` | `bindings` 逐项记录绑定的单元格和凭据。 |
| `outputs/fair_value_columns/replay.jsonl`、`report.json` | `expected_cell` 是根据原表列角色给出的坐标，`official_gold_cells` 是数据集原有的坐标，`candidate_cells` 是实际执行位置。 |
| `outputs/fair_value_columns/source_smoke.json`、`raw_source_smoke.json` | 从原表跑通的输入及轨迹。`column_role_selection` 给出请求角色、表头和筛选后的候选。 |
| `outputs/fair_value_columns/sources.jsonl`、`source_profile.json`、`interpretation/` | 新报告的输入、上下文清单和模型表格结构解释。 |

