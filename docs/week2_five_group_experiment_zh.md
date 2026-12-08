# 本周实验二：修复后35/15五组对照

入口：`python scripts/run_week2_five_groups_v1.py`。默认新目录 `outputs/hybridqa_week2_exp2_35_15_v2_output64k/`，不覆盖旧35/15结果。

## 设置

- 沿用足球35训练/15评测划分，从空Schema、空函数库顺序训练。
- 当前代码包含完整构图提示、命名公理及项目内算子实现。
- 使用 `.env` 主模型与 `.env.judge` Judge；角色配置写入清单，不保存密钥。
- 主模型输出预算默认65536 token，本次请求超时900秒；Judge输出预算6000 token。实际配置记录在清单中。
- 若模型以 length/max_tokens 截断，保存失败缓存并停止，不将截断当作空图或问答错误计分。高预算仍可能截断。
- 本次从第1题、空S/F开始，不复制旧v1检查点；旧目录保留。启动与运行不执行Git命令，清单的git_commit留空，以代码哈希和快照记录实际实现。
- 每轮最多一次联合修复；函数仍按“可执行”准入，答案正确性单独评分。
- 三组冻结评测共享同一最终S/F及实现、模型配置；串行执行，已完成检查点可恢复。传输失败不会给该题补0分。
- 评测15题历史上已使用，因此属于同划分对照，不声称是新的未见测试集。

## 五组结果

1. 在线修复前：本轮起草、构图及函数组合后的首次Agent结果。
2. 在线修复后：本轮最终采纳版本的Agent结果；未采纳候选时不拿候选分数冒充最终分数。
3. 最终S/F重构35题：每题独立用其完整上下文和最终Schema重新构图。
4. 最终S/F复用35题：读取本轮训练最终采纳图的字节一致副本，不调用构图模型。与其他组相同的执行器可按最终S的声明在内存推导逻辑后果，不重新抽取语料。
5. 最终S/F测试15题：每题只用自己的上下文构图并作答，禁止测试时修复S/F。

所有组使用官方HybridQA EM和token F1，同时报告正确题数。五组共155份评分；训练修复前与修复后各35份，冻结评测共85题。

## 输出与字段

| 文件/目录 | 含义 |
|---|---|
| `manifest.json` | 数据划分哈希、模型角色、代码哈希、Git提交和实验规则 |
| `implementation_snapshot/` | 本次代码/提示词快照 |
| `prepared/` | 原35/15准备数据的本地副本 |
| `train/questions/NNN/` | 当前题需求、起草S、初答、诊断、修复候选、采纳S/F/G及分数 |
| `round_audit/NNN.json` | 每轮定义变化及来源轮次 |
| `round_audit/history_guard.json` | 历史快照的文件哈希；后续轮次逐次检查，发现改写即停止 |
| `round_audit/summary.json` | 哪些轮次改变过早期定义的汇总 |
| `frozen/` | 最终S、OWL、F和冻结校验 |
| `train_replay/` | 最终S/F重新构图的35题回放 |
| `saved_train_replay/` | 最终S/F复用训练原图的35题回放 |
| `test/` | 最终S/F构图评测15题 |
| `five_group_summary.json` | 五组题数、正确数、EM/F1、评分复核和历史审计汇总 |
| `five_group_questions.json` | 每道训练题的标准答案与四组训练结果 |
| `report_zh.md` | 五组汇报表和逐题对照 |
| `run_state.json` | 当前阶段、已完成阶段、重试次数及错误；沿用同命令恢复 |
| `graphs/`、`cypher/` | 训练采纳图、重构训练图、测试图的汇总与Neo4j文件；原图回放复用训练采纳图 |

`round_audit/NNN.json` 的 `stages` 分为：

- `draft_and_compose`：上一轮采纳版本到本轮初答版本的变化。
- `repair_proposed`：修复候选拟作的变化，包括尚未进入最终F的函数提案。
- `repair_adopted`：本轮初答版本到最终采纳版本的差异；应结合 `repair_attempted`、`repair_gate` 判断是否实际采纳修复，也可能包含回退。
- `cumulative_adopted`：上一轮采纳版本到本轮最终版本的变化。

每项变化记录 `kind/id/action`（类别、ID、新增/修改/删除）、`changed_fields`、`first_introduced_round`、`affects_earlier_definition`、`before/after`。`definition_changed` 区分只更新证据/来源的情况。旧快照不可修改，但之后累计S/F可以修改先前定义，两者分开统计。

当前边界：审计给出结构变化与题目表现，不自动证明某次定义修改是其他题退化的唯一原因。需要固定图/函数/参数的后续对照才能进一步归因。
