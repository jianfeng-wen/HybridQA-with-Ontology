# 需求分析与可复用函数 v2

本次新增独立需求分析，连接到 Schema 起草、函数组合、Judge 和联合修复。默认沿用原 HybridQA 足球35题训练数据；没有重新执行完整35题或15题评测。旧实验与原始数据保留。

## 流程

$$
R_t=\operatorname{Analyze}(T,D_t),\qquad
D_t=(q_t,\widetilde C_t)
$$

T 是总体任务说明。每轮只分析当前问题及其上下文。这里的上下文视图包含显式表头、三行实例、全表行首标签、表格介绍和全部关联文本，与之前约定一致。不输入标准答案。

$$
(S_t,B_t)=\operatorname{Draft}(S_{t-1},R_t,\widetilde C_t,\Psi_{t-1})
$$

R 是需求清单，S 是类、关系、属性、约束；B 记录每项需求映射到哪些 Schema 元素。程序核对元素存在且类型相符；语义是否充分仍是模型判断，不等于已经证明完整。

$$
G_t=\operatorname{Build}(C_t,S_t),\qquad
\widehat F_t=\operatorname{Compose}(O,S_t,G_t,q_t,R_t,F_{t-1})
$$

构图仍使用当前题完整语料和 Schema，不把需求清单或问题直接塞给构图器。需求通过 Schema 影响构图。函数组合同时参考 R、S、G 和已有 F；先考虑已有函数，再考虑修改或新增。修复继续联合修改 S/F，并更新需求覆盖记录。

## 函数的复用要求

应生成“按指定进球数选择记录，再查询球员绰号”，而不是“查询109球球员”。进球数是参数；类名、属性名、关系方向是结构，可以固定。程序拒绝写死的实例查询条件、当前图节点编号、未使用参数、实例默认值、限定已见名称的枚举，以及用 top_k=1 掩盖歧义。

允许依据 Schema 的领域函数，不要求一个函数包办所有问法。参数化不代表跨数据集通用；多跳路径是否适用于新上下文、图是否抽取充分，还要独立验证。Agent 仍用只读 Schema、实例图执行结果和函数说明回答；没有新增基础算子直调或跨函数结果传参。

## 代码与提示词

| 文件 | 用途 |
|---|---|
| `src/fibo_hybridqa/requirements_v2.py` | R 的结构、证据和问题槽位校验；需求覆盖检查；函数参数化检查。 |
| `scripts/run_hybridqa_function_v2.py` | 独立 v2 顺序训练入口，接入 R 到起草、组合、诊断和修复。默认新输出目录。 |
| `prompts/function_pipeline_hybridqa_v2/requirements.md` | 需求分析提示词。 |
| 同目录 `draft.md`、`compose.md`、`judge.md`、`repair.md` | 下游如何使用 R、如何生成和审核可复用函数。 |
| `src/fibo_hybridqa/source_units_hybridqa_v2.py` | 单独绑定 v2 单位提示词的构图适配器；算法沿用 v1。 |
| `tests/test_requirements_v2.py` | 证据、覆盖、下游传递及不同图/参数下组合函数执行检查。 |

## 新产物字段

每轮的 `requirements.json`：

| 字段 | 含义 |
|---|---|
| `question_id` / `context_id` | 当前训练题、对应语料编号。 |
| `request_key` | 模型请求缓存索引。 |
| `requirements.task_scope` | 当前任务范围。 |
| `answer_kind` | 期望答案类型：text、numeric、list。 |
| `needs` | 需要表示的实体、关系、属性或限制。 |
| `needs[].id` / `kind` / `description` | 需求编号、类别、说明。 |
| `needs[].required` | 是否为当前任务必要需求。 |
| `needs[].evidence` | 原始语料地址 `source_id` 和逐字引用 `quote`。 |
| `query_slots` | 问题明确给出的可变条件，如球队、年份、进球数。 |
| `query_slots[].name` / `kind` | 槽位名称与值类型；不是答案。 |
| `query_slots[].query_quote` | 问题中的原文片段，程序校验其确实存在。 |
| `query_slots[].description` | 条件的意义。 |
| `reasoning_pattern` | 可复用的推理步骤概述，不是当前答案。 |
| `limitations` | 缺失证据、歧义等限制。 |

`schema_draft_patch.json` 包含 `schema_patch`（类/属性/约束补丁）和 `coverage`（需求到 Schema 的映射）。修复输出 `repair_patch.json` 在原有字段之外增加 `requirement_coverage`，更新这份映射。

`requirement_coverage.json` 和 `requirement_coverage_adopted.json` 分别核对起草后、最终采纳后的 Schema：

| 字段 | 含义 |
|---|---|
| `checks[].requirement_id` | 对应哪项需求。 |
| `status` | covered 已映射；unsupported 暂无支持；invalid_binding 元素缺失或类别不对。 |
| `schema_ids` / `reason` | Schema 元素编号及映射或不支持的原因。 |
| `required` / `missing_schema_ids` | 是否必要、哪些引用元素已不存在。 |
| `counts` | 各状态数量。 |
| `all_required_covered` | 必要需求是否全部通过映射检查。 |
| `semantics_verified` | 固定为 false：存在性/类别检查不能证明语义正确。 |

`initial/function_portability.json`、`candidate/function_portability.json`：

| 字段 | 含义 |
|---|---|
| `functions[].function_id` | 被检查的函数。 |
| `passed` / `issues` | 静态参数化检查是否通过、发现的问题。 |
| `empirical_generalization_verified` | 固定为 false：静态检查不是独立泛化实验。 |
| 顶层 `passed` | 本批候选是否全部通过上述静态检查。 |

`function_tests.json` 继续保存实际执行测试。`arguments=null` 表示从原问题提取参数；具体参数对象表示显式测试另一种参数组合。`answers_question=false` 的额外测试只检查执行，不用当前题答案给它算正确率。若测试失败，当前实现会把该函数从本轮可调用集合中排除。

## 已有边界

需求覆盖可以显式标为 unsupported，由 Judge 诊断；当前没有把“所有需求 covered”设为冻结的充分条件。HermiT 只检查逻辑，不验证是否抽全实例。原有单位识别脆弱点、重构图遗漏、旧图回归不足和跨函数传参仍待单独修复。

v2 的 frozen replay/infer 入口沿用当前冻结 S/F 协议；旧15题已经看过结果，再用它们只能作诊断比较，不能当成新的独立泛化评测。若仅用 `--indices 10` 冒烟，不能冒充完成35题训练或完整回放。

## 运行

在项目目录使用已有 conda 环境：

```powershell
& D:/conda_envs/envs/fibo-hybridqa/python.exe scripts/run_hybridqa_function_v2.py --stage train
```

默认输出 `outputs/hybridqa_football_requirements_v2/train`。本次真实单题验证另存于 `outputs/hybridqa_football_requirements_v2/smoke/train`；该目录的 manifest 仅包含第10题，不能续接成另一份划分。
