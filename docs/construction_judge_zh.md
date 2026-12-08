# Judge 生成和回放固定资产构图修复

本轮把固定资产的人工类别修复扩展为可生成、校验和试用的结构化建议。规则在原表找到固定资产范围、具名毛额或成本小计和相邻明细，再检查旧解释是否仍把行名当作指标。只有在各列期间、单位、主体、范围一致且明细金额与原表毛额相等时，才创建同一成本指标和独立类别。建议只改类别和指标绑定。

试用图保存在独立目录。应用后再次用现有算子核对列表、明细加总和原毛额单值，检查所有观测的覆盖、非目标观测和目标的原值、标准化值、倍率及来源。只有这些检查通过才记录 accepted_trial。无表头单位或证据不足的上下文保留原构图处理。未知倍率回归复用已有原报数观测，确认仍可抄录且标准化计算继续阻断。

## 文件用途

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/construction_judge.py | 自动识别布局、生成结构化建议、重新从原表验证和应用绑定。 |
| scripts/evaluate_construction_judge.py | 生成独立试用图、运行防错检查、确定性回放和新题问答。 |
| tests/test_construction_judge.py | 核对原解释未改、折旧和小计不被改写、重复执行不再建议。 |
| configs/construction_judge_cases.json | 固定的两道新表列表题及人工核对答案。 |
| outputs/judge_construction/fresh | 10 份新的源数据、profile 和解释结果。结构沿用表格构图说明。 |
| outputs/judge_construction/proposals.json | 自动建议及未建议原因。 |
| outputs/judge_construction/decisions.json | 逐表试用采纳、拒绝或不改。 |
| outputs/judge_construction/accepted | 采纳后的独立解释、图谱和问题报告。 |
| outputs/judge_construction/replays.jsonl | 各期间的毛额单值、明细列表和加总回放。 |
| outputs/judge_construction/guard_checks.json | 故意错误的建议阻断和未知倍率回归。 |
| outputs/judge_construction/qa_traces.jsonl、evaluation.json | 新题前后对照及整体计数。 |

## 字段说明

- proposals.items 的 context_id、status 定位财报和状态。no_proposal 表示规则未输出可执行建议，reason 说明原因。proposed 时 plan 中的 source_sha256、interpretation_sha256 防止输入漂移。operation 为 group_gross_components。layout.detail_rows、columns、gross_row 是表中零基位置，evidence 为 source、quote 组成的原表和正文证据。changes 中的 cell_id、before、metric、category、retained_ids 是目标单元格、原维度绑定、建议共同指标、建议类别和必须保留的期间、单位、主体及范围绑定。
- decisions.items 的 status 为 accepted_trial、no_proposal、rejected 或 unavailable，reason 记结果理由。folder 指向试用图。applied_changes 的 before、after 是应用前后的实际维度 ID。reconciliations 的 component_cells、gross_total_cell、components、total 记录明细位置、小计位置及原表尺度的数值。
- replays 每行包含 context_id、component_cells、gross_total_cell。before_total、after_total 是同一毛额单元格的取数，after_sum 是修复后明细加总，after_list 是逐项金额。这些子对象沿用算子 execution 的字段。
- guard_checks.items 的 probe 为检查名，expected、actual、passed 记录预期原因、实际原因和是否匹配。无 context_id 的未知倍率项是上一轮观测的额外回归。
- 问题配置的 context_id、question、cells、values 对应财报、问题、原表单元格和类别加标准化金额。qa_traces 中 version 是 before 或 after，reference_cells、candidates、listing、answer_match、evidence_match 保存参考位置、实际候选、类别组及评分。plan、execution、failure 沿用现有问答轨迹。
- evaluation 的 model、case_sha256 记录模型和问答配置指纹。outcomes 统计各决策，no_proposal_reasons 统计不改的原因，guard_checks_passed、guard_checks 为防错通过数和总数，qa_answer_matches 是修复前后成功数，qa_cases 是题数。

## 当前结果与适用范围

对 10 份此前未用于这条规则或人工修复的财报运行。2 份训练划分的新表自动提出建议并通过试用校验，分别改了 8、6 个单元格。8 份没有改动，其中 4 份原本已有共同指标和类别，4 份涉及非固定资产、限定租赁范围、毛额未具名或观测不全。两个新表列表题由 0/2 变为 2/2，两个年度各自的明细加总和原毛额都通过。10 项人为改坏的方案检查以及 1 项未知倍率回归全部通过。

这是规则设计后的工程检查。新增财报覆盖验证划分和训练划分，修复成功的两份财报来自训练划分，自拟题在判断候选结构后冻结并执行。规则没有覆盖未命名单独小计或不同口径的小计，也没有推断未知倍率。试用档案供复核，不写回原图谱。

```powershell
python -m fibo_hybridqa interpret-tables --cohort evaluation --sources outputs/judge_construction/fresh/sources.jsonl --profile outputs/judge_construction/fresh/profile.json --output outputs/judge_construction/fresh/interpretation
python scripts/evaluate_construction_judge.py
python -m pytest -q
```

