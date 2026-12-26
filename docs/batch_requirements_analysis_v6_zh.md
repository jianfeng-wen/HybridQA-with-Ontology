# v6 整批需求分析：Analyze(T, Dt)

## 论文依据与实现边界

本机论文《Toward Effective and Reliable LLM Agents via Dynamic Ontology》§3.2（PDF 第 3 页）将需求分析写为 `R = Analyze(T, Dt)`：输入任务描述和本轮完整的查询—语料样本，输出任务范围、关键实体关系与任务约束，给下一阶段 Schema 一个明确目标。该段没有规定逐条需求必须附带逐字实例事实引文，也没有给出 Analyze 的完整提示词或精确 JSON 字段。

本机 `../Oak` 的 README 和复现报告明确说明它是独立复现，其简洁的 scope/entities/relations/constraints 提示只能作为复现参考，不能称为作者官方代码。本项目运行时继续使用自身代码与内置 vendor，没有导入该兄弟仓库。

## 旧实现为何阻断

旧 R 要求所有需求输出 `{task, quote}`，再在对应题号的语料中查找逐字引文。这是本项目额外施加的工程约束，混合了概念需求说明与实例事实引用。

第 2、14、29 题整批的两次运行均在此处失败：模型给真实原句配错 task，三次内部重试仍未完全纠正。原文校验正确拦截了错误，但模型尚未生成 Schema，流程已经被引用复制任务阻断。历史目录 `batch_three_20261219_233713` 及 `_retry1` 保留，不修改、不补记答案分数。

## 当前 Analyze

输入明确包含 `task_description`（T）和 `tasks`（Dt）。每个样本保留原问题、全部表格行和关联文本，不输入参考答案。只联合起草一份 R，不对单题单独起草。

R 保留 purpose、scope、glossary、modeling_distinctions、全局 needs、任务能力问题 competencies 和 limitations。每条 need 包含：

| 字段 | 含义 |
| --- | --- |
| id、kind、description | 全局需求 ID、实体/关系/属性/约束类型及描述 |
| required | 是否为当前目标必需的表达能力 |
| tasks | 该概念需求适用的原始任务编号，不表示证据所有者 |
| basis | task、corpus 或 modeling_hypothesis |
| source_refs | 已展示的语料单元编号，可选；corpus 类型必须有至少一个 |
| evidence | 程序从 source_refs 还原的非空文字来源地址及原文，模型不填写 |
| structural_evidence | 程序从空单元格 source_refs 还原的来源、行列、表头及原始空白值；没有伪造 quote，模型不填写 |

`basis=task` 表示由 T 或问题提出的建模需要，例如“支持球队→城市→人口的查询”。它不必附带某座城市的人口事实。`basis=corpus` 表示观察到的语料结构，例如“表格及原文出现不同容量口径”，必须选择对应单元。`basis=modeling_hypothesis` 表示需要后续验证的领域建模假设，不能据此认定某个主键、基数或实例事实已经成立。

需要引用时，模型仅选择已展示的 `T14_P0S0` 等编号。程序把该编号所对应的原文与来源作为一对完整还原，不让模型分别抄写 quote 和猜测 task，也不根据生成文本静默寻找另一个来源。未知编号、重复编号、无引用的 corpus 观察、无效任务或能力问题绑定均拒绝；独立错误汇总后一次反馈。

当前批次接口为 `task_specification_v3`：所有展示的表格单元格均可寻址，包括空白格。空白格在输入视图标记 `reference_kind=empty_cell`，引用后仅进入 `structural_evidence`；只能证明这一来源位置未填写，不能证明现实中不存在该事实，也不能当作零、false 或不适用。显式 `0`、`false`、`N/A` 仍作为原文保留。通用缺失值处理也可作为 task 需求，无须编造实例引文。

Schema 起草分别接收文字 `evidence_index` 和空格 `structural_index`。空格有助于考虑可选属性，但 Schema 定义仍引用非空表头或正文；将空格地址用作文字证据会反馈具体修正方向。旧单题引用接口默认保持只接收非空文字，不把结构记录混入其事实证据。

共享需求适用于哪些任务，与其语料锚点来自哪里，是两个不同字段。源自一个样本的结构观察可为共享概念提供依据，但不能被当作其他样本的实例事实。

## 保留的校验与风险

Schema 的变更定义仍须引用当前批次原文，别名地址与引文必须属于同一单元；实例图的事实证据校验也保留。R 中的任务要求不自动变成事实，建模假设不自动成为已证明约束。

校验反馈还区分“缺少实体类”和“文字属性错放在对象关系列表”：若对象属性的 range 是未声明为实体类的 string/decimal 等受支持字面量类型，汇总全部属性 ID，明确要求移到 data_properties_upsert、将 range 改为 datatype 并保留原 ID/证据，不再建议创建 string 这样的类。程序不会自动改写模型的 Schema；修正响应仍需重新通过全部检查。

来源编号合法只能证明来源与原文可还原，不能证明模型选对了语义证据、需求无冗余或 Schema 已满足需求。产物明确写入 `grounding.semantics_verified=false`。后续 Schema 覆盖、整图执行及 Judge 仍须检查语义问题。

## 代码与验证

- `src/fibo_hybridqa/batch_requirements_v6.py`：Analyze 提示、三类需求依据、引用还原、汇总校验及产物协议。
- `scripts/run_batch_hybridqa_v6.py`：把正式任务描述传给批次 Analyze。
- `tests/test_batch_requirements_analysis_v6.py`：任务需求无实例引文、建模假设、引用地址还原、错误汇总和错误引用拒绝。
- `tests/test_batch_pipeline_v6.py`：更新正式接口测试，保持整批流程及完整语料检查。

全套 674 项测试及 P0 回归通过。真实 API 在新目录 `outputs/batch_requirements_20261219_234712` 使用原先失败的 2/14/29 三题；Analyze 首次调用通过，生成 16 条任务需求、8 条语料观察、2 条建模假设。24 个源引用均按原编号还原，`analysis_validation.json` 保存核验结果。Schema 和主键选择也首次通过，初次 Schema 为 10 类、28 条对象属性、20 条数据属性、6 条约束，HermiT 检查通过。

初次整批合图得到 236 个实体、558 条关系、204 条属性事实，引用绑定检查通过。初次函数生成因将实体记录传给要求 ID 列表的 `start_entity_ids` 被类型检查拒绝，已触发配置的一次整批修复。最终批次状态以该目录的 `summary.json` 为准；R 的来源链验证不等于完整问答验收或图充分性证明。

本轮已完整结束：修复轮的函数提案仍因 selector 与绑定值数量不一致被拒绝，最终函数库为空，三题全部弃答，EM/F1=0，Judge 未通过，`freeze_ready=false`。这次验证解除的是 R 的引用错配阻断；当前新的主要阻塞是 F 生成的组合类型与查询参数契约。没有把函数失败改记为 R 已得到语义认证，也没有把代码与形式检查通过当作整批问答通过。
