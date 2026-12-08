# 两期比较的同行证据

本轮处理 Agent 选操作数时跨到另一条财务明细或合计的问题。递延收入在构图时已经保留。此前增长率能使用 r3c1 和 r3c2，但另一道同样写作 deferred value 的差额题取了递延所得税资产合计。原表还列有递延销售成本、递延所得税负债合计，段落没有给 deferred value 规定唯一含义。

候选入口处理明确给出两个年份的差额和变化类问题。先用原始行名与可核验的分组标题匹配问句。只有一个可确认的表示时，才选择该行，核对两期的列标题证据、期间、单位、指标、主体、作用域、类别和原始金额，然后把限定后的图谱候选交给原规划器。请求含糊、明确提及多条不同财务行或缺少操作数时，保存原因。公允价值列角色仍由前一层处理。候选限定作用在查询视图，原图谱与算子保持原有版本。

## 验证

| 原表问题 | 选中的单元格 | 结果 |
| --- | --- | --- |
| 原问句：递延价值差额或增长率 | 无 | 说明行语义歧义 |
| 明确问递延收入差额 | r3c1、r3c2 | 900,000 |
| 明确问递延收入增长率 | r3c1、r3c2 | 2.25% |
| 明确问递延所得税资产总额差额 | r9c1、r9c2 | −5,700,000 |

5 个诊断用例通过，其中 2 个验收点是正确识别歧义。明确指标后，上一版也能在这三个对照问题上答对。新开发集选 3 份有明细及合计的表，8 道原题的严格答案和原表坐标均通过，上一版也答对这 8 道。结果体现了对明示行名问题的兼容性。旧测试集中增长率的原问句曾匹配数据集标注，新版对原问句仍要求明确行语义。定向回放与旧整体评估分开。

由原表端到端运行：

```powershell
python -m fibo_hybridqa.candidate.row_runtime --release outputs/frozen_runtime/release.json --source outputs/comparison_rows/source_smoke.json --question "What was the change in deferred revenue in 2019 from 2018?"
```

## 产物和字段

| 文件 | 用途 |
| --- | --- |
| `src/fibo_hybridqa/candidate/comparison_rows.py`、`row_runtime.py` | 从原表获取行名、分组标题和列年份证据，确定查询视图，并接入候选问答。 |
| `scripts/prepare_comparison_rows.py`、`scripts/evaluate_comparison_rows.py` | 准备新开发集表格，运行已知表和新表的坐标、数值、拒绝用例。 |
| `tests/test_comparison_rows.py` | 覆盖明确明细、分组总额、多行歧义、缺少观测和年份引文错位。 |
| `outputs/comparison_rows/report.json`、`replay.jsonl` | `expected_cells` 是人工按原表定位的坐标，`candidate_cells` 是执行实际选择的位置，`coordinates_ok` 验收坐标或预期拒答，`answer_ok` 验收数值或预期拒答，`baseline` 和 `candidate` 保存两组原始轨迹。 |
| `outputs/comparison_rows/source_smoke.json`、`raw_source_smoke.json` | 原表输入和端到端轨迹。`comparison_row_selection` 记录可选行、年份、绑定成功时的候选单元格和原文证据。 |
| `outputs/comparison_rows/sources.jsonl`、`source_profile.json`、`interpretation/` | 独立报告的原表文本、源清单和模型结构解释。 |

