# 函数驱动闭环 v4：改动、结果与字段说明

日期：2026-12-04。

本轮按照要求，暂不增加独立需求分析模块，也不增加需求到 Schema／函数的核对机制。保留旧 v3 及其结果，另建 v4 验证入口。当前仍不引入 FIBO。

## 1. 这次具体改了什么

1. **函数真正承担回答任务。** Agent 只选择函数、引用函数结果或拒答；没有直接查图、计算或读原文的动作。查图等基础算子由函数内部调用。
2. **参数自动从问题中提取。** 例如先从问题提取年份 2019，再按 Schema 的年份属性匹配本题图谱中的实体 ID，避免把“2019”误当成实体 ID。
3. **组合步骤先检查，再执行。** 检查算子参数名、必填参数、列表和单值、步骤引用、输出类型；保留实体主键和来源。修复投影丢主键、聚合不能接收迭代器等问题。
4. **Judge 有明确的错误分类。** 区分 Schema、构图、函数缺失、函数实现、参数提取、执行器和答案输出问题。诊断必须引用原文或真实执行记录。
5. **修复必须用目标函数验证。** 使用原问题自动提参后执行，检查是否答对，并回放已通过的旧函数。Schema 与函数分别决定是否采纳，不再仅因回答 F1 小幅下降而整包否决。
6. **答案由程序复制。** Agent 提交结果 ID，程序直接取函数值，避免模型再次抄写长小数而被判错。
7. **构图补全身份和期间绑定。** 使用完整的当前上下文及 Schema 构图，不提供问题或标准答案；缺少主键、期间路径或有被隔离的事实时，最多进行一次结构反馈重建。
8. **数字、单位分开保存。** `597,961` 规范保存为 `597961`；原文证据保持原样，百万等倍率另存。未知单位不猜测，带问题的单位不影响无关正文事实。

## 2. 当前流程

每轮一题，延续上一轮的 Schema 和函数库：

$$S_t=\operatorname{Draft}(S_{t-1},q_t,\operatorname{Sample}(C_t))$$

其中 Sample 为表头、最多三行样例和文本。类、属性、关系由模型起草，不预先塞入固定财报类。

$$G_t=\operatorname{Build}(S_t,C_t)$$

构图使用当前完整语料，不输入问题或标准答案。先验证 Schema 的结构及 OWL 一致性，再构图。

$$\widetilde F_t=\operatorname{Compose}(O,S_t,G_t,q_t,F_{t-1},\Psi_{t-1})$$

O 为基础算子。组合产物是声明式函数步骤，先通过参数和步骤类型检查，再用当前问题实际执行。

$$A_t=\operatorname{Agent}(q_t;\widetilde F_t),\quad s_t=\operatorname{Eval}(A_t,y_t)$$

函数执行器内部使用 Schema 和图谱；Agent 的动作仅有调用函数、提交执行结果、拒答。

$$\Psi_t=\operatorname{Judge}(q_t,C_t,y_t,S_t,G_t,\widetilde F_t,A_t,s_t)$$

训练标准答案仅用于评估和诊断，不作为构图输入。若需要修复，生成 Schema／函数补丁或重建反馈，重新构图、执行目标函数、重新回答、回放旧探针，再分别决定是否采纳。当前每题最多一次联合修复，不是无限修到答对。

冻结后，重新根据最终 Schema 构建每个上下文的实例图谱。推理不再起草或修复 Schema／函数。

## 3. 本轮验证结果

选用原35题训练序列中的第1、2、12、34题，覆盖定义、差值、百分比变化和年份查询。其中第34题为已有诊断题，并非原始 TAT-QA 题。

| 验证方式 | 题数 | 正确数 | EM | F1 |
| --- | ---: | ---: | ---: | ---: |
| 顺序训练，修复后的当前版本 | 4 | 4 | 100% | 100% |
| 最终 Schema／函数冻结后重新构图回放 | 4 | 4 | 100% | 100% |

最终资源：9个类、5个对象属性、12个数据属性、4项 OWL 约束、4个通过任务验证的函数。

冻结回放审计：4次 `call_function`、4次 `finish`，3次实际槽位提取请求；答案均来自冻结函数的真实执行结果。数值格式修复前曾是3/4，原记录保留。

这些是训练侧工程验证，不能当作独立测试集结果，也不能据此声称达到100%的泛化效果。此前工程尝试目录 `function_pipeline_v4_pilot`、`function_pipeline_v4_validation` 以及未修复数字格式的回放目录均保留，不混入上表。

## 4. 新代码文件分别做什么

所有路径相对于项目根目录 `D:\研究生\知识图谱\code\FiboHybridQA`。

| 文件 | 用途 |
| --- | --- |
| `src/fibo_hybridqa/operator_contracts.py` | 九个公共算子的接入：八个图操作的参数检查与适配，以及运行时槽位提取入口 |
| `src/fibo_hybridqa/function_models_v4.py` | 函数、参数、槽位和步骤的数据格式及检查规则 |
| `src/fibo_hybridqa/sequential_schema_v4.py` | Schema起草、校验、补丁与OWL导出；增加主键声明 |
| `src/fibo_hybridqa/oak_runtime_v4.py` | 函数内部查图、筛选、投影、聚合、计算及单位检查 |
| `src/fibo_hybridqa/graph_bindings_v4.py` | 按Schema路径核对实体身份及年份绑定 |
| `src/fibo_hybridqa/source_units_v4.py` | 原文单位识别、数值规范化、图谱构建及结构反馈 |
| `src/fibo_hybridqa/frozen_function_agent.py` | 只能调用F的Agent、自动提参、实体解析、结果提交 |
| `src/fibo_hybridqa/judge_v4.py` | 分类诊断、修复路由与独立验收规则 |
| `src/fibo_hybridqa/model_client_v4.py` | 模型调用客户端，使输出token限制真正生效 |
| `prompts/function_pipeline_v4/*.md` | draft起草、units单位、build构图、compose组合、agent推理、judge诊断、repair修复提示词 |
| `scripts/run_function_pipeline_v4.py` | 顺序训练、冻结训练回放及原15题推理入口 |
| `scripts/audit_function_pipeline_v4.py` | 只读检查冻结资源、动作类型及答案来源，不调用模型 |
| `tests/test_function_pipeline_v4.py` | 验证类型、主键、提槽、单位、数字格式及结果引用等关键行为 |

九算子不是“九个都作为Agent工具”：八个图操作用于函数内部，提槽由调用函数前的执行器自动完成；计算和文本截取是额外内部辅助步骤。

## 5. 实验文件及字段

主要训练目录：`outputs/function_pipeline_v4_contract_pilot`。

冻结回放目录：`outputs/function_pipeline_v4_contract_pilot_replay_verified`。

### Schema

`schema_final.json` 是最终训练 Schema，`schema_final.owl` 是它的 OWL 导出。每轮 `schema_draft.json` 为起草版，`schema_candidate.json` 为修复候选，`schema_adopted.json` 为实际采纳版。

| 字段 | 含义 |
| --- | --- |
| `classes` | 实体类型列表 |
| `object_properties` | 实体之间的关系 |
| `data_properties` | 实体到数值、文字等的属性 |
| `constraints` | 类互斥、最少／最多关系数量等约束 |
| `id / label / description` | 程序标识、显示名称、含义说明 |
| `evidence` | 原文依据；`source_id`定位来源，`quote`为原文片段 |
| `origin` | `explicit`表示原文明确出现，`modeling_inference`表示建模推断 |
| `parents` | 父类ID列表 |
| `primary_key` | 识别同一个实体所用的属性路径；多条路径共同组成键 |
| `domain / range` | 属性从哪类实体出发／指向哪类实体 |
| `datatype` | string、integer、decimal等字面值类型 |
| `numeric_role` | quantity数量、identifier编号／年份、scalar无量纲值、unspecified未明确 |
| `period_path` | 沿哪些关系／属性找到该数值的期间 |
| `comparison_keys` | 跨期计算需要保持一致的口径路径，不要求年份相同 |
| `kind / class_id / other_class / property_id / count` | OWL约束类型、约束类、另一类、目标属性及数量 |

`primary_key`、`period_path`、`comparison_keys` 主要由执行器检查，不等同于全部都已转换成 OWL 公理。

### 函数

`functions_final.json` 是最终可用函数库，每轮 `function_patch.json` 是新增／修改提案，`functions_adopted.json` 是采纳后版本。

| 字段 | 含义 |
| --- | --- |
| `id / label / description / evidence / origin` | 标识、名称、用途、原文依据及来源类型 |
| `parameters` | 函数需要的输入参数 |
| `name / kind` | 参数名及类型，例如number数值、entity实体ID |
| `required / default / nullable` | 是否必填、缺省值、是否允许空值 |
| `slot` | 如何从自然语言问题提参；含type类型、description描述、enum允许值 |
| `resolver` | 如何将语义值匹配为实体ID；class_id限定类，property_id指定属性，match为exact或name，min_score为名称匹配阈值 |
| 参数的 `class_id / property_id` | 对实体／事实／Schema元素参数的类型或属性限制，不是参数值本身 |
| `steps` | 函数内部按顺序执行的步骤 |
| 步骤的 `id / operator / arguments` | 步骤名、算子名、算子参数 |
| `$param / $step / path` | 引用函数参数／前一步结果／结果内部字段路径 |
| 步骤的 `parameter / expression` | lookup辅助步骤引用的参数名／calculate计算表达式 |
| `output_step / output_kind` | 哪一步是返回值，以及返回numeric、text或list |
| `semantic_task` | lookup、definition、difference、ratio等任务种类，辅助选择检查规则 |
| `answer_ready` | 是否能直接作为答案，false表示仅为辅助函数 |
| `schema_dependencies` | 此函数使用的类和属性ID |

函数补丁的 `upsert` 为新增或覆盖，`remove_ids` 为删除项，`tests` 为验证用例，`rationale` 为修改原因。测试中的 `arguments:null` 表示从原问题自动提参，而不是人工填写图谱ID；`answers_question:true` 表示要检查完整任务答案。

### 实例图谱与单位

每轮 `initial/graph.json` 和 `candidate/graph.json` 分别为原始版和候选版；冻结回放为 `questions/序号/graph.json`。

| 字段 | 含义 |
| --- | --- |
| `entities` | 实体；id为实例ID，class_id为所属类，label为名称 |
| `object_facts` | 关系事实；subject主体，predicate关系，object客体 |
| `data_facts` | 属性事实；subject主体，predicate属性，value原报值的规范形式 |
| 事实的 `id / evidence` | 事实ID及原文依据 |
| `unit` | kind单位种类、unit单位名称、multiplier倍率、evidence单位证据 |
| `issues` | 模型报告及程序收集的问题，可能包含Schema暂不能表达的内容 |
| `quarantined` | 未通过检查的实体／事实；含kind、item原记录、reason原因 |
| `binding_issues` | 重建后仍存在的主键或期间路径问题 |
| `build_feedback` | 重建后仍存在的绑定或隔离反馈；空列表表示这些检查未发现问题 |
| `build_request_keys` | 每次构图的模型缓存键 |
| `context_id / schema_sha256` | 部分产物附带的上下文ID／使用的Schema摘要 |

`source_units.json` 保存 `units` 单位目录、`bindings` 数值单元格到单位的对应、`issues` 问题和 `unit_validation` 未验证单位记录。binding的 `cell_aliases` 是当前源内数字格的临时别名，`unit_id` 指向单位目录。构图响应中的 `unit_ref` 随后展开为完整 `unit`。

### 执行、诊断和验收

| 文件 | 主要字段 |
| --- | --- |
| `function_tests.json` | tests测试记录，available_function_ids已执行且未发生执行错误的可调用函数；status检查执行成功，semantic_status检查答案正确，parameter_extraction记录提参，result／function_trace记录成功结果或失败前轨迹 |
| `agent_trace.json` | events逐步动作及observation执行反馈，answer最终答案，answer_from_function答案函数，result_id引用结果，support来源事实，abstained是否拒答，reason停止原因 |
| `diagnosis.json` | summary总体诊断；issues问题列表，每项含category分类、target_id目标、observation现象、execution_refs执行依据、evidence原文依据、root_cause_hypothesis原因猜测、repair_action建议、acceptance验收要求、blocking是否阻塞 |
| `repair_routes.json` | issue_id问题、category分类、route处理方向、blocks_freeze阻塞标记；实际自动阻止冻结的是未解决的blocking执行器问题 |
| `repair_patch.json` | schema_patch本体补丁、function_patch函数补丁、graph_feedback重新构图反馈 |
| `repair_gate.json` | schema_status和function_status分别为采纳／待验证等状态，logical_ok逻辑检查，task_function_answer_passed函数任务检查，regression_failures旧用例失败，before_structure／candidate_structure结构检查，before_score／candidate_score答案分数 |
| `result.json` | sequence训练序号，question_id／context_id问题与上下文，initial／final修复前后评分，issue_categories问题类别，runtime_blockers运行时阻塞，candidate_preserved候选评估完成标记，committed_functions当前累计采纳函数数，previous_*_sha256上一轮资源摘要 |
| `probes.json / new_probes.json` | 已通过函数的回归夹具；记录question_id、function_id、arguments、graph和预期value。只用于训练侧回归，不提供给测试Agent |
| `summary.json` | completed已完成数，expected预期数，em／f1平均得分，functions函数数，runtime_incidents执行器问题，freeze_ready是否具备基本冻结条件，results逐题结果；回放还标记scope |
| `manifest.json` | 实验配置、使用的题号、公开动作、提示词／代码／Schema／函数摘要及scope，便于确认版本一致 |
| `audit.json` | status核对结果、failures失败项、schema_counts规模、frozen_functions函数数、agent_actions动作次数、internal_operator_steps内部步骤次数、slot_extraction_requests提槽请求数、em／f1及逐题results |

执行记录中 `parameter_extraction` 的 `slots` 保存槽值及证据，`resolutions` 保存槽值到实体ID的对应，`arguments` 是真正传入函数的参数，`request_keys` 是提槽缓存键。内部步骤的 `step_id / operator / arguments / value` 分别表示步骤名、操作、输入及输出，失败时保留错误与此前轨迹。

`logical_validation.json` 是HermiT结果；`graph.ttl`为实例图的RDF导出；`cache`为模型响应缓存，不是最终本体。

## 6. 后续运行

在项目目录执行，解释器使用 `D:\conda_envs\envs\fibo-hybridqa\python.exe`。

完整35题训练：

```powershell
$trainIndices = (1..35) -join ','
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_function_pipeline_v4.py --stage train --indices $trainIndices --output outputs/function_pipeline_v4_train35
```

然后冻结并用最终Schema重新构图，回放35题：

```powershell
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_function_pipeline_v4.py --stage replay --training outputs/function_pipeline_v4_train35 --output outputs/function_pipeline_v4_train35_replay
```

最后才是原15题推理：

```powershell
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_function_pipeline_v4.py --stage infer --training outputs/function_pipeline_v4_train35 --replayed outputs/function_pipeline_v4_train35_replay --output outputs/function_pipeline_v4_test15
```

此次尚未运行以上全量实验。原15题已被多轮分析，应称为开发回归集；正式泛化实验仍需另外留出未参与开发的新题。

## 7. 当前仍有限制

- 每轮仅一次联合修复；执行器缺陷会阻止冻结，需要工程修正，不让模型自行改Python代码。
- HermiT发现起草本体逻辑不通过时当前会停下，尚未做多轮自动逻辑修复。
- 旧探针首先回放已保存图谱上的函数，不代替最终Schema重新构图回放；因此本轮两种检查都做了。
- 当前主要实现参数结构和常见步骤的类型检查，还不是完整静态类型系统。
- 4题没有覆盖全部算子和领域；八个图算子的接口另有自动化测试。类和关系的泛化质量仍需原35题重训和更大独立验证。
