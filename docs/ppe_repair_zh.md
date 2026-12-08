# 固定资产构图修复与原报数

本轮处理此前列表问答暴露的两份固定资产表。规则按源表及已有解释的哈希校验后应用。原文件保留，修复后的解释、图谱和回归位于 outputs/ppe_repair。这是两份表的工程核对，尚未用于一般财报的自动类别归并。

第一份表的正文明确写着资产按成本计量，表头明确写着 Dollars in Millions。土地、建筑及改良、机器设备的金额分别对应资产类别。新增同一个成本指标，期间、来源和单位保留。两年金额分别与表里的毛额小计对上。累计折旧、毛额和净额行继续保留各自指标。

第二份表有美元符号，但可用表格和五段原文没有明确货币倍率。删除模型提出的百万倍率，保留源数和行列位置。部分非数值候选仍不会生成金额观测。已知币种也保留待定。保留为原报数的观测仅可用于明确请求读取原表的查询或列表。计算使用标准化数值，未知倍率会阻断。

## 文件

| 文件 | 用途 |
|---|---|
| configs/ppe_repair.json | 固定两份待修表的源、解释哈希和核对项。 |
| src/fibo_hybridqa/ppe_repair.py | 应用复核后的解释改动，验证范围与两年的成本小计。 |
| src/fibo_hybridqa/table_interpretation.py | 允许经过复核的未知倍率金额以原报数入图。 |
| src/fibo_hybridqa/qa_operators.py、query_planner.py | 区分原报与标准化读取，阻断未知倍率后的金额计算。 |
| src/fibo_hybridqa/judge.py | 识别类别缺失和原报数仍缺倍率的情况。 |
| scripts/evaluate_ppe_repair.py | 构图、Judge 前后回放及七项问答与拒答回归。 |
| tests/test_reported_amounts.py | 检查原报数、未知倍率阻断以及模型自行切换数值模式的拦截。 |
| outputs/ppe_repair/{gross_category,reported_only} | 修复后的两份财报解释、观测、问题和 RDF。 |
| outputs/ppe_repair/construction_review.json | 修复操作和源金额调节核对。 |
| outputs/ppe_repair/replays.json、traces.jsonl、evaluation.json | 规则回放、实际问答轨迹和七项汇总。 |

## 新增与关键字段

- 修复配置 gross_category、reported_only 对应两种修复。folder 指向原解释目录，source_sha256 和 interpretation_sha256 固定原数据与解释。detail_rows、year_columns、gross_total_row 描述成本比较范围，metric_label、policy_evidence 是共同指标与正文依据。unit_id、expected_old_scale、monetary_label、review_note、labels 保存原单位、需撤销的倍率、新标签、审核理由和原表标签。labels 对象中的 source 或 sources 保存原表短位置。
- construction_review.items 每项记录 mode、context_id、source_sha256、before_count、after_count 和 reported_only_count。changes 包含 cell_id 或 dimension_id，以及 before、after、source_keys 和适用的 reason。reconciliations 记录 component_cells、gross_total_cell、components、total，均采用原表尺度。
- observations 的 reported_number 是解析后的原表数。normalization_status 为 reported_only 时，normalization_factor 和 normalized_value 均为 null。RDF 以 reportedNumber 和 normalizationStatus 保存同一信息，原报观测没有 numericValue 三元组。issues 中 unverified_monetary_scale 表示原报数已保存但倍率未核实。
- query.value_mode 默认 normalized。用户明确要求按原表读取时可用 reported，限 lookup 或 list_observations。answer.value_mode 显示该结果为原报数，normalization_status 保留标准化状态。如果原规划尝试自行改用原报，value_mode_adjustment 保存 proposed、executed、reason，实际按默认标准化执行。normalization_scale_unknown 表示无法标准化。
- replays.items 每项含 case_id、before_judge、after_judge、normalized、reported、normalized_sum。前两个是诊断报告，后三个记录标准化列表、原报列表及标准化加总的实际执行。轨迹中的 expected_failure 是预期拒答码，passed 表示答案或拒答符合预期。evaluation.items 保存 case_id、passed、failure、answer，model 和 notes 说明运行模型及范围。

修复后第一份保持 12 条观测，其中 6 条获得共同成本指标与类别绑定。第二份从 0 条恢复到 23 条原报观测。2019 年的两个目标原报数是 14,689 和 2,766，倍率待定。对两项的标准化列表和标准化加总均返回阻断。七项固定回归包含上述处理、原无形资产列表、区域销售列表、单值和分部资产加总，全部按预期。样本用于回归，不提供泛化估计。

```powershell
python scripts/evaluate_ppe_repair.py
python -m pytest -q
```

