# 35题逐题构建 Schema 与函数、联合修复

## 本轮流程

采用用户确认的逐题版本：按原35道训练题的顺序推进。每次只处理当前题及其上下文；共享的是上一轮学习出的Schema和函数库。没有逐份抽取再全局合并，没有FIBO，没有预置财报领域类名和关系名。

```text
初始：S为空，F为空

第t题：
1. Draft(当前题，当前表头+3行实例+正文，上一版S，上一轮反馈)
2. 检查引用和证据，将S导出OWL，用HermiT检查
3. Build(当前题，当前完整表格和正文，S) → 当前实例图G
4. Compose(通用算子，S，G，当前题，上一版F，上一轮反馈) → 候选函数F
5. 在G上测试函数；仅把本次测试通过的函数交给Agent
6. ReAct(当前题，S，G，F) → 工具轨迹和答案
7. Eval → 官方EM/F1或诊断题评分
8. Judge(S，G，F，轨迹，评分，当前原文) → 本体问题、函数问题
9. Repair → 类/关系/属性/约束与函数的联合补丁
10. 重新构图、合成并测试函数、重新问答，记录修复前后的变化
11. 通过证据、类型和逻辑检查的版本进入下一题；问答退化也如实保留
```

每题最多一次问答后的联合修复。逻辑不通过时额外允许一次起草修正。本轮不将单题文字F1的变化直接当作本体质量判据；记录退化，不掩盖。

这是针对表格+文本的逐题适配试验，不宣称复现了原论文的全部采样策略和所有形式化检查。

## 哪些是模型生成的，哪些是程序提供的

模型生成：类、继承、对象属性、数据属性、支持的约束、实体事实、函数名称/签名/执行步骤，以及联合修复补丁。

程序提供：JSON字段格式、OWL标准类型、证据和类型检查器、HermiT调用、通用查询/查值/安全计算算子。固定JSON字段不等于预定义领域本体。

函数以受限的小程序表示，不执行模型任意Python代码。当前支持：

- `lookup_fact`：读取实例图中的数据事实。
- `lookup_schema`：读取模型生成的类/属性描述，并携带该元素的原文证据。
- `calculate`：组合前述结果做加减乘除、求和、最小/最大、计数。
- Agent额外有 `query_graph`：按模型生成的类、属性、实体或文字筛选图事实。

函数参数是事实编号、Schema元素编号或标准倍率。数字实例必须来自图事实，不能把标准答案写进函数。

## 输入与采样

原数据：`outputs/six_arm_35_15/prepared/train/sources.jsonl` 和 `questions.jsonl`。35题对应10份上下文，其中33道原TAT-QA题、2道既有口径诊断题。

起草只看：检测出的列标题行、全部第一列行标题、按首/中/尾取的3行数值实例，以及全部正文。取样规则与行号写入每题的 `input.json`。程序识别标题边界可能存在误差，可直接核对该文件。

构图看当前上下文的完整原文，以避免只有3行样本就漏掉题目所需数值。训练标准答案仅供评分，不作为起草、构图或合成的输入；Judge收到模型自身答案与评分。

## 提示词位置

`prompts/sequential_schema/` 中：

| 文件 | 作用 |
|---|---|
| draft.md | 从当前题和采样表文起草/更新Schema |
| build.md | 按当时Schema从当前完整原文构图 |
| compose.md | 基于Schema、图谱、问题和旧函数合成函数及测试 |
| agent.md | ReAct选择查询、计算、函数、回答或拒答 |
| judge.md | 分别诊断Schema和函数问题 |
| repair.md | 产生联合修复补丁 |

## 输出文件与字段

主目录：`outputs/sequential_schema_35_v1`。端到端调试产物在另外的 `sequential_schema_smoke_*` 目录，不混入正式35题结果。

### 主目录

| 文件 | 作用 |
|---|---|
| manifest.json | 输入/提示词/实现版本、题目顺序、空初始Schema、通用算子、采用规则和修复预算 |
| model_configuration.json | 本次模型名称、协议设置、温度、思考设置和模型承担的角色；不存密钥 |
| progress.json | 完成多少题、当前Schema哈希和逐题结果 |
| schema_final.json / schema_final.owl | 最后一题之后累计得到的Schema及OWL |
| functions_final.json | 最后一题之后累计函数库；具体上下文能否用仍需对应测试 |
| latest_feedback.json | 上一题诊断、实际采纳结果和最终评分，供下一题使用 |
| summary.json / report_zh.md | 汇总指标、结构变化和逐题结果 |
| artifact_audit.json | 最终版本链、图谱来源隔离、原数据哈希、类型证据检查和最终HermiT复核 |
| cache/*.json | 模型原始响应、用量、验证失败及重试记录；不包含API密钥 |

`manifest.input_hashes`和`raw_train_sha256`锁定原数据；`prompt_hashes`锁定提示词；`implementation_sha256`、`core_sha256`标识实现。`function_composition`说明受限程序形式，`joint_schema_function_repair`说明联合修复开关，`adoption_policy`说明保留逻辑有效补丁并报告问答退化的策略。

`max_agent_turns`为每题Agent最多5步。网络超时重试时，在`implementation_history`追加实现哈希以保留维护记录；不改变原题目、提示词和已有检查点。缓存调用会记录transport_error，而不会把网络异常当作模型回答错误。

### 每题目录 questions/001…035

| 文件 | 作用 |
|---|---|
| input.json | 当前题、采样表文、上一版Schema哈希 |
| schema_previous.json / functions_previous.json | 进入当前题前的累计内核 |
| draft_patch.json | 当前题起草补丁与调用缓存编号 |
| schema_draft.json / .owl | 本题起草后的Schema |
| validation_draft*.json | 起草版逻辑校验；若修过逻辑，则保留复验 |
| initial/ | 首次构图、函数合成/测试、问答和评分 |
| diagnosis.json | 实际Judge反馈 |
| repair_patch.json | 联合补丁和本体/函数差异 |
| schema_repaired.json / .owl | 提议修复后的Schema |
| validation_repaired.json | 修复版逻辑校验 |
| repaired/ | 修复版重新构图、合成/测试和问答评分 |
| schema_adopted.json / .owl / functions_adopted.json | 实际带入下一题的版本 |
| result.json | 本题结果、版本哈希、修复类型和采纳情况 |
| repair_error.json | 修复执行失败时的错误类型；原始有效版本保留 |

### Schema字段

外层四组：`classes`类、`object_properties`对象关系、`data_properties`数据属性、`constraints`约束。

每个元素共有：

- `id`：模型选择的稳定编号。
- `label`：名称。
- `description`：含义和建模说明。
- `evidence`：原文依据，每条含 `source_id` 和原句 `quote`。
- `origin`：`explicit`为原文明示；`modeling_inference`为建模抽象。程序检查引用是否存在，不将其当作语义金标。

不同元素的字段：

- 类的 `parents`：上位类编号。
- 对象属性的 `domain`、`range`：连接哪类主体、哪类对象。
- 数据属性的 `domain`、`datatype`：哪类主体的哪种字面值；当前支持string、decimal、integer、date、dateTime、boolean。
- 约束的 `kind`：disjoint_classes类不相交，min_cardinality最少数量，max_cardinality最多数量。
- `class_id`、`other_class`、`property_id`、`count`：约束作用的类、另一类、属性和数量；不适用字段为null。

Schema补丁中的 `*_upsert` 表示新增或替换完整元素，`remove_ids`表示删除；`rationale`是理由。它们会真正改变Schema结构，不是仅改词汇注释。

### 实例图 initial/graph.json、repaired/graph.json

- `context_id`：当前上下文。
- `schema_sha256`：严格按哪版Schema构图。
- `build_request_key`：构图调用的缓存编号。
- `entities`：实体，每项含 `id`、`class_id`、`label`、`evidence`。
- `object_facts`：对象关系，每项含 `id`、`subject`、`predicate`、`object`、`evidence`。
- `data_facts`：字面值关系，每项含 `id`、`subject`、`predicate`、字符串形式的 `value`、`evidence`；值类型由Schema的数据属性决定。
- `issues`：模型抽取问题和校验问题。
- `quarantined`：被类型/证据检查隔离的实体或事实；每项含kind、原item和reason。不进入实际图谱，原响应在cache中保留。
- `graph.ttl`：上述有效事实的RDF表示。

它与旧固定Observation协议的 `graphs.json` 不同：节点类型和谓词由当前模型Schema决定。

### 函数文件

每个 `functions.json` 中的函数共有 `id`、`label`、`description`、`evidence`、`origin`，另有：

- `parameters`：签名。每个参数的name是名称，kind为fact、schema_element或number；class_id/property_id为类型限制，description为用途。
- `steps`：执行步骤。每步含id、operator，以及适用的parameter或expression。
- `output_step`、`output_kind`：返回哪一步，返回numeric还是text。
- `schema_dependencies`：依赖哪些类/属性编号，防止Schema改名后还调用失效函数。

`function_patch.json` 的upsert/remove_ids是真正新增、替换或删除函数；tests列出当前图上的具体参数和purpose；rationale为原因。

`function_tests.json` 保存每条测试的status和result/error。`available_function_ids`是本题可调用的函数。测试只证明当前参数能运行，不证明金融语义或数值答案正确。

### Agent、诊断和评分

`agent_trace.json` 的events逐步记录action、工具observation和request_key；answer是最终kind/value；support/evidence是支持事实和原文；abstained/reason表示拒答或失败。

`diagnosis.json` 的schema_issues与function_issues分别记录目标、problem、proposed_change、evidence；repair_needed表示至少一类问题需要修复；other_issues保存抽取、规划或评分问题。

`evaluation.json` 的em/f1是当时答案得分，reference_kind区分原题/诊断题；graph_quality记录有效实体/事实及隔离数，function_quality记录测试通过/失败数、可用函数数和实际调用次数。

`result.json` 的initial/final为修复前后评分；schema_repair_adopted和function_repair_adopted分别标记真实语义修复；qa_score_regressed标记问答退化；repair_rejected_reason说明未采用原因。draft_changes、repair_changes、composition_changes、function_repair_changes保存具体编号变化。semantic_modified排除仅证据或origin变动，避免把补引用计作本体语义修复。

`summary.by_reference_kind`把原题和诊断题分别汇总；questions_with_score_regression记录退化题数。结构变多、函数能运行都不直接等于答案更正确。

`artifact_audit`中的continuity逐题核对Schema和函数版本链；graph_checks核对实例图只引用当前上下文，并与构图Schema哈希一致；graph_fact_counts记录有效/隔离事实；final_hermit为最终逻辑结果；duplicate_class_labels提示同名类供人工检查；adopted_repair_examples保存具体修复编号。semantic_quality_limit说明这些检查不是独立语义金标。

## 怎么判断效果

优先检查类的抽象层次、关系的定义域/值域、不同期间/口径能否表达、原文证据是否支持新增结构，以及修复前后的具体变化。类越多不是越好。

summary中的EM/F1是逐题在线训练分数，不是独立测试分数，也不是最终冻结版本在同一批题上的统一回放。相同模型承担生成、回答和Judge；当前没有独立人工本体金标。原33题使用本地官方TAT-QA评分，2道诊断题单列统计。

没有完整回放历史题检查遗忘；函数前置条件目前主要是类型与证据可用性，复杂业务条件仍可能缺失。HermiT通过也不等于金融语义正确。

## 执行与恢复

```powershell
& 'D:\conda_envs\envs\fibo-hybridqa\python.exe' scripts/run_sequential_schema.py
```

同样命令可从完成的题目检查点恢复；输入、题目数量或提示词改变时必须使用新的输出目录。不能在不同版本间偷偷混用结果。
