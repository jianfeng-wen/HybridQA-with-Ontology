# Judge 本体诊断试点

本阶段读取已有评估轨迹、同版本观测图谱、源资料及人工核对的替代证据。Judge 用规则拆分构图覆盖、候选召回、规划和算子问题。必要时用原算子重放，并对照评估标注。人工参考只用于诊断和回放，在正常推理中不会用于选择候选或操作数。此次实现一轮有依据的修订，修改由工程执行。

## 文件用途

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/judge.py | 根据缺失位置和原始计划定位问题，调用现有算子验证诊断。 |
| src/fibo_hybridqa/query_planner.py | 补充数值查询提示，要求明确询问金额、百分比和以年计的使用寿命时读取相应数字。公开默认入口使用新提示；评估可显式传入旧提示。 |
| scripts/evaluate_judge.py | 在前一轮 FIBO 评估轨迹上运行规则与回放，并用相同图谱、候选和模型比较新旧提示。 |
| tests/test_judge.py | 验证数值回放确实命中参考才归因到规划，以及构图缺失可与召回遗漏区分。 |
| outputs/judge_pilot/diagnoses.json | 逐题逐组诊断和各类型计数。 |
| outputs/judge_pilot/replays.jsonl | 每行一个带执行细节的反事实或替代证据回放。 |
| outputs/judge_pilot/repair_traces.jsonl | 旧提示和新提示各一条实际模型运行轨迹。 |
| outputs/judge_pilot/repair_comparison.json | 配对修复结果，重点列出使用寿命题。 |

## 诊断与回放字段

| 字段 | 含义 |
|---|---|
| diagnoses.items[].case_id、arm、context_id | 题目、原实验组和财报 ID。 |
| reference_cells | 原评估固定的参考单元格，代表一条可核查的证据链。 |
| findings | 该题的发现列表，原评估通过且无待核查问题时可为空。 |
| findings[].stage、code | 问题所在阶段及诊断类型。 |
| findings[].cells、suggestion | 涉及的表格位置及面向下一轮的修改建议。 |
| finding_counts、scope | 按诊断类型的计数及适用范围。 |
| replays 的 type、verified | 回放类型及是否核验通过。 |
| replays 的 execution | 实际执行轨迹。补齐列表的探针保存多次独立 lookup，其余保存单次执行。 |
| repair_traces 的 version、operation | before 旧提示、after 新提示及模型选中的算子。 |
| repair_traces 的 candidate_cells、selected_cells、reference_cells、reference_answer、answer_match | 固定候选、实际取数位置、固定参考位置、参考答案、答案匹配结果。plan、execution、failure、usage 等沿用原轨迹。 |
| repair_comparison 的 model、prompt_sha256、runs_per_version、answer_matches | 模型名、每个提示版本的哈希、运行次数和答案匹配计数。 |
| repair_comparison 的 target、paired | 特定使用寿命题对照及所有配对。每项的 before、after 含 operation、answer_match、selected_cells、failure。 |

三类回放对应三个已知问题。

- force_all_reference_observations 将候选换成全部参考位置，逐项运行 lookup。verified 表示类别和数值逐项符合参考。之后检查 Query 是否支持 list。这样能同时报告召回缺项和列表输出能力缺失。
- replace_text_with_lookup 在原候选中对同一个单元格执行 lookup。verified 表示实际读取并得到参考数值。
- alternate_evidence 使用原候选对分部资产明细进行求和。verified 要求操作数与审核记录一致、数值匹配参考合计，且审核摘录可在原文找到。固定参考召回的统计口径保留。

## 结果

无形资产列举题两组均可从补齐后的三个单元格分别读出金额，但现有算子缺少逐项返回类别与金额的操作。使用寿命题的两个原始轨迹均选中同一个数字单元格却调用 text，强制用 lookup 后得到 5 年。分部资产题增强组替代证据通过回放，保留原合计单元格未进入前四的结果。

采用固定候选配对运行旧提示和新提示，各运行 24 次（12 题乘 2 检索组）。使用寿命题两组均从错误的 text 改为正确的 lookup。总体匹配由 19/24 增到 21/24。此次修改针对已知题完成，泛化需要在未用于修订的数值问法和文本问法上另测。

```powershell
python scripts/evaluate_judge.py
python -m pytest -q
```

