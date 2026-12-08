# 独立财报难例的 FIBO 召回对照

从 TAT-QA test_gold 选取 6 张表，排除训练和开发集的完全相同表格，以及 157 个已留档实验上下文的表格 ID 和可核对的完全相同表格。这里的独立性按上下文和表内容判定。样本是定向选择，发行人层面的独立性未核验。

按原始表格与段落编写并锁定 24 道题和证据坐标，随后审核 FIBO。题目包含 12 道改写、6 道相近口径和 6 道表头原词题，证据坐标依据原文标注。每张表用已冻结的 v8 构图，两组共用同一图谱。同一排序器分别使用本地标签与原文、本地标签与原文加 FIBO。映射附带的术语只参与加分。

债务承诺表首轮两次生成均有表文链接校验错误。单独重试时沿用原文、解释提示和校验，重试成功。两组都使用重试后图谱。首轮结果保存在输出根目录，主结果位于 `recovery/`。

逐条检查了 15 条原文锚点。其中 13 条挂接到有源证据且仅应用于对应原表行的图谱维度，2 条驳回。候选来自既有本体索引的词面检索，也保留手工查证的本体术语，例如将债务行映射到更宽的债务工具。后者作为检索参考。

| 题组 | 图谱包含全部标注观测 | 本地完整 Top-8 | FIBO 完整 Top-8 |
| --- | ---: | ---: | ---: |
| 改写 | 12/12 | 9/12 | 9/12 |
| 相近口径 | 6/6 | 4/6 | 4/6 |
| 表头原词 | 5/6 | 5/6 | 5/6 |
| 合计 | 23/24 | 18/24 | 18/24 |

FIBO 在两道债务题触发加分，全部题的 Top-8 成员未变。两道题的标注单元格名次也未变，其中一道的两个目标分别位于第 6 和第 9 名。23 道图中有完整证据的题有 5 道未完整召回。正确观测进入或退出 Top-8 的试验条件均未满足，本轮排序后没有追加 Agent 问答。

## 构图诊断复核

本轮缺失的 `ebitda_4` 来自净亏损单元格 `r2c2`。共享解释已将其识别为观测，构图器对原文 `$ (50.5)` 返回 `unsupported_number`。这是带币种符号和括号的金额格式处理问题。

回查此前 39 道原题报告中的 10 条构图诊断。3 道 Roper 题确有金额观测未构建，日志显示缺少可核验的金额倍率。另 7 道题的标注位置是表头、行名等维度证据，已经由图谱中的维度引用。原评分只把观测坐标当作覆盖，所以将这 7 题标为构图缺失。复核结果另存，旧实验报告保留原评分。维度证据覆盖只说明坐标已被引用，规划和问答仍需逐题检查。

## 文件和字段

| 文件 | 用途与字段 |
| --- | --- |
| `configs/fibo_independent_cases.json` | `tag`、`uid` 定位样本，`group` 是题型，`question`、`gold_cells` 是固定问句和证据。 |
| `configs/fibo_independent_mappings.json` | `anchor` 是原表锚点，`term` 是本体术语 IRI 的末段，`purpose` 与 `reason` 记录参考用途和审核依据。 |
| `scripts/evaluate_fibo_independent.py` | `build` 冻结输入并构图，`score` 可重放首次排序，`recover` 复用或生成重试解释并重放主评估和诊断。 |
| `manifest.json`、`sources.jsonl`、`source_profile.json` | 冻结清单、原始证据和解释批次索引。清单的 `prior_contexts_checked` 是查重上下文数，`sources_digest` 校验原文，`runtime` 指明 v8。 |
| `interpretation/`、`construction.json`、`recovery/construction_recovery.json`、`graphs.json` | 解释、首次构图结果、重试日志和供排序读取的图谱。 `initial_failures` 保存首次失败，`retried` 保存复跑状态。 |
| `recovery/mapping_review.json`、`recovery/ranking_manifest.json` | `lexical_candidates` 是词面召回，`dimension_ids` 是实际挂接维度，`reference` 保存启用的术语及定义。清单锁定图谱、映射和排序器指纹。 |
| `recovery/rankings.jsonl`、`recovery/report.json` | 排名文件的 `ranking` 保存全量候选及加分项。报告的 `missing_from_graph` 保存缺失坐标，`target_ranks` 保存目标名次，`targets_entering_top_k`、`targets_leaving_top_k` 保存目标入选变化。 |
| `recovery/judge_queue.json` | `prior_diagnoses` 汇总旧题复核，`prior_questions` 保存证据原文、维度和错误，`independent_construction_issue` 保存新表的解析报错。 |
