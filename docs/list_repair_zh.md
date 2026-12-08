# 类别金额列表修复

本轮回放 Judge 的无形资产列举诊断，新增列表算子及类别检索。问答会在明确列举请求中优先找同指标、期间、单位、主体、范围的观测组，按类别覆盖选候选。只使用词法、现有本地绑定和可用本体参考。标准单值与加总调用沿用原来的候选与提示。

候选路由识别 list、enumerate、respectively 等问法，以问题中的明确年份和类别缩小范围。排除合计及明确排除的 Other，选择与所问指标匹配的组。排除短语中的术语不参与匹配指标，避免把“排除百分比”当成要求百分比。分组有歧义时回到常规排序。分组成功后，如候选上限容纳不了所有可见成员，Agent 返回检索失败。列表算子也会拒绝遗漏已知成员、重复类别、混用指标或单位。这里核验的是当前已构图的观测集合，原表中的漏抽取还需构图诊断。

## 文件与字段

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/list_retrieval.py | 路由列举请求、按类别检索和构建候选图。 |
| src/fibo_hybridqa/qa_operators.py | 新增 list_observations，返回各项观测及来源。 |
| src/fibo_hybridqa/query_planner.py | 为列举请求提供列表操作和所需候选，并校验计划。 |
| src/fibo_hybridqa/__main__.py | 为自然语言入口接入类别检索。 |
| src/fibo_hybridqa/judge.py | 检查函数库中的实际列表算子名。 |
| tests/test_list_repair.py | 核对排除词、候选上限、部分列表和指标约束。 |
| configs/list_repair_cases.json | 固定四份新财报的测试题与参考。 |
| scripts/evaluate_list_repair.py | 运行人工回放、四组对照、普通算子检查和新题。 |
| outputs/list_repair/fresh | 4 份新财报的 sources.jsonl、profile.json、表格解释和图谱。字段沿用表格构图文档。 |
| outputs/list_repair/manual_replay.json | 固定三个原表位置对列表算子的验证。 |
| outputs/list_repair/traces.jsonl | 每次检索、规划、执行及诊断。 |
| outputs/list_repair/evaluation.json | 与 Judge 来源相连的评分汇总。 |

题目配置包含 id（用例）、context（财报）、question（问题）、cells（参考单元格）、expected（类别和标准化金额数组）。第二份固定资产表只检查图谱覆盖，expected 为 null。

结构化 Query 的 operation 使用 list_observations，selectors 每个选择器定位一个观测。answer.kind 是 list，answer.value 为对象数组。每项 category、value、unit、currency 分别对应类别、标准化金额、单位类型和已知币种。cell_id、source_id、observation_id 保存表格位置、原始证据 ID 和图谱观测 IRI。完整原文和换算依据在 execution.operands[].evidence。

listing.eligible_observation_ids、eligible_count、complete 分别表示当前可用分组的全量观测、数量和候选预算能否覆盖。无法形成唯一分组时 listing 为 null。规划目录的 available_items 对应可选维度组合。incomplete_list_coverage 指分组不完整或选择器未覆盖已知分组；list_requires_unique_categories 指缺类别或重复类别；incompatible_* 指同一列表内的量纲或范围不一致。

轨迹的 group 标识目标题、控制题或新题，arm 标识四组，list_operator_enabled 与 category_retrieval_enabled 为开关。candidates、selected_cells、reference_cells、reference_answer 分别记录候选、实际取值、参考位置及答案。full_graph_coverage 指完整图谱是否已有所有参考位置，all_reference_recalled 指是否进入本次候选，evidence_match 核对操作数集合，answer_match 比对答案。diagnosis 概括优先发现的失败阶段。manual_replay 的 verified 为实际列表与要求是否一致。汇总保存 top_k、model、fresh_cases_sha256、planner_prompt_sha256、list_guidance_sha256、judge_input_sha256，items 记录每题每组的核心指标。

## 本轮结果

在同一 Top-4 上，仅补算子时检索仍只覆盖 2/3 项，仅补检索时 3/3 项召回但无列表输出。两者同时启用后，三项公允价值都正确返回。普通单值和分部资产加总两道控制题保持正确，分部题仍用两条明细作为替代证据。

四份新财报的自拟题中，区域净销售额和剩余预计费用两题完整匹配。两份固定资产财报的缺口分别是未建立类别绑定与倍率证据不足导致没有数值观测。原始列表题来自修复用例，新题为工程抽查。

```powershell
python -m fibo_hybridqa interpret-tables --cohort evaluation --sources outputs/list_repair/fresh/sources.jsonl --profile outputs/list_repair/fresh/profile.json --output outputs/list_repair/fresh/interpretation
python -m fibo_hybridqa build-interpreted --analysis-dir outputs/list_repair/fresh/interpretation --output outputs/list_repair/fresh/graphs
python scripts/evaluate_list_repair.py
python -m pytest -q
```

