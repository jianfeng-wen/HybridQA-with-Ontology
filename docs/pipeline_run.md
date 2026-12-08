# Pipeline 框架运行说明

当前入口是 `scripts/run_pipeline.py`。它用 TAT-QA 原始表格和正文跑一轮训练侧构建、评估、诊断和冻结，再用冻结包对独立上下文重建图谱并推理。默认小样本包含此前检查过的案例，用来验证阶段衔接。独立指本轮训练与推理上下文隔离。

## 运行

在项目根目录使用已有的 `fibo-hybridqa` Conda 环境。程序读取项目的 `.env`，使用同一版本配置的模型，并调用本地 Java HermiT。每次完整运行指定新的输出目录。

```powershell
python scripts/run_pipeline.py --config configs/pipeline_smoke.json --output outputs/pipeline_smoke_rerun
```

已有冻结包可直接运行新的推理样本。配置中的 `inference` 可改成另一批题，程序拒绝与冻结包训练源重复的表格 UID 或完全相同的表格内容。

```powershell
python scripts/run_pipeline.py --release outputs/pipeline_smoke_v1/release.json --config configs/pipeline_smoke.json --output outputs/pipeline_inference_rerun
```

在另一个输出目录发起下一轮训练时，`--feedback` 可读入上轮 `training/diagnosis.json` 的训练建议。当前把建议保存在新一轮需求规格中，供后续修复实现使用。

## 阶段与字段

| 产物 | 用途及主要字段 |
| --- | --- |
| `configs/pipeline_smoke.json` | `task` 为任务描述，`seed_release` 为继承的 v14 发布清单，`namespace` 为任务本体命名空间。两批样本按 `split` 与表格 `uid` 定位。题目用原标注 `order` 或显式 `question` 与 `answer` 指定，`evidence` 是期望引证坐标。 |
| `inputs.json` | 固定本次输入的校验值，包括配置、语料文件、种子版本、运行脚本、模型配置及可选反馈。 |
| `sources.jsonl`、`questions.jsonl`、`source_profile.json` | 依次记录每个上下文的原始表文、每题的 ID 与问题正文、当前阶段的上下文清单。参考答案等到评分时才参与比较。 |
| `interpretation/summary.json`、`interpretation/<目录>/interpretation.json` | `results` 记录逐源抽取状态和结果位置。`interpretation` 保存维度、单元格语义分类与文本关联，`source_sha256` 按源内容校验，`request_key` 用于模型结果缓存。 |
| `training/requirements.json` | `dimension_counts` 统计识别出的维度，`question_routes` 统计任务路径，`competency_questions` 是训练侧能力问题，`constraints` 与 `previous_round_proposals` 保存约束和上轮反馈。 |
| `training/fibo_candidates.json` | 每项用 `concept_id` 唯一标识训练词汇，带 `semantic_role`、`evidence` 和 `candidates`。候选列表由本地 FIBO 索引按字面相似度召回，候选的 `review_status` 为待审核，`mapping_relation` 预留映射类型。 |
| `training/schema.json`、`task.owl`、`schema_validation.json` | Schema 固定任务类、对象与数据属性，并加入从训练维度抽取的候选词汇。`task.owl` 是 Protégé 可读的本地 OWL。`status`、`consistent` 和 `unsatisfiable_classes` 记录任务 OWL 的 HermiT 结果。 |
| `graphs.json`、`alignment_audit.json`、`graph_validation.json` | 按上下文保存图谱、构图过程和校验结果。`observations` 记录观测值及其维度绑定，`scope_links` 记录正文口径到表格观测的关联，`issues` 记录上下文、重复标识、维度引用和证据来源问题。 |
| `training/functions.json` | `routes` 声明 ReAct 动作协议，`lookup_probes` 记录在各训练图谱上实际执行的查询及结果，`validated` 表示所有训练图谱都通过查询探针。`inherited_registry` 指向经校验加载的历史函数注册表。 |
| `traces.jsonl`、`evaluation.json` | `trace.events` 记录 Agent 的动作及工具观察，`trace.execution` 记录最终执行结果。`answer_correct` 是严格匹配，`valid_evidence`、`missing_evidence` 和 `invalid_citations` 分别记录已验证、缺少和无效的引证。 |
| `training/diagnosis.json`、`freeze_gate.json` | `proposals` 记录建议修复的阶段、失败和证据缺项。`applied_repairs` 记录本轮已采纳的修改。`required_routes` 与 `answered_with_citations_routes` 比较要求覆盖和实际执行的路径，`passed` 为冻结门禁结果。 |
| `release.json`、`run.json` | `release.json` 签入运行期资源及其校验值，保存训练表格身份，用于冻结推理。`run.json` 汇总两个阶段的答题与引证成绩、发布 ID 和待修复数。`inference/inference_inputs.json` 将推理源内容、问题与版本绑定。 |

训练和推理都生成各自的构图和轨迹产物。Schema 借用任务模板，FIBO 作为候选术语来源，HermiT 核验范围为任务 OWL。函数阶段组装既有的受控工具，冻结门禁检查三条路径及其引证。Judge 输出可回传的训练诊断。本轮采用自定义严格匹配与来源坐标核验作为流水线检查口径。

## Schema 驱动与函数修复试点

入口是 `scripts/run_schema_repair_pipeline.py`，默认配置为 `configs/schema_repair_pipeline.json`。在已有 Conda 环境中从项目根目录运行，每次选择空的输出目录。

```powershell
python scripts/run_schema_repair_pipeline.py --output outputs/schema_repair_next
python scripts/run_schema_repair_pipeline.py --release outputs/schema_repair_pipeline_run/release.json --output outputs/schema_repair_inference_next
```

训练使用一份 TAT-QA 重列报告。诊断先发现图谱观测缺少口径字段，补丁增加任务本体中的 `ReportingBasis`、`hasReportingBasis` 和实例约束。随后复用基础图谱，从原始表头与正文抽取口径、写入图谱。基础差值函数在两条不同口径观测上返回数值后，第二个诊断生成函数补丁，把校验算子加入可执行步骤。对照通过后生成 `release.json`。冻结入口用另一份原始财报生成图谱，把口径字段和来源交给 ReAct，调用冻结的函数。

| 文件 | 字段含义 |
| --- | --- |
| `configs/schema_repair_pipeline.json` | `train`、`inference` 分别指定训练与推理财报。 `training_replay` 中的 `operation` 和 `cells` 让两次训练回放使用相同调用。 `remove_paragraph_for_control` 指定缺证据对照中清空的段落。冻结 Agent 自己选择单元格。 |
| `training/before/schema.json`、`training/schema.json` | 修补前后的 Schema。`instance_constraints.reporting_basis.values` 是允用口径，`require_paragraph_for` 指定必需正文证据的口径，`missing_evidence` 指示缺证时标记待验证。`task.owl` 导出类和属性定义，可在 Protégé 中查看。 |
| `training/graphs.json`、`inference/graphs.json` | 每条有明确口径标记的观测可带 `reporting_basis`。其中 `value` 是原报、重列或重述，`status` 是已验证或未验证，`paragraph` 和 `evidence` 记录正文坐标与引文。 |
| `training/before/function.json`、`training/function.json` | `signature` 是可校验的调用参数协议，`operations` 是 lookup 和差值的执行步骤。修复后，第一步先验证观测口径和证据。 |
| `training/diagnosis.json` | `schema_patch` 记录检测到缺失字段的观测坐标和增加的约束。`function_patch` 记录问题触发条件、观察到的两个口径、加入的算子及受影响的操作。 |
| `training/repair_replay.json` | `before`、`after` 保存相同函数调用的前后结果。`missing_note` 保存缺正文证据的结果，`schema_effect` 统计口径字段覆盖，`gate` 给出各项回放是否通过。 |
| `release.json`、`inference/traces.jsonl` | 发布清单绑定 Schema、函数和相关代码的哈希。轨迹的 `trace.events` 显示模型调用和返回值，`trace.execution.steps` 显示实际执行的函数步骤。 |

覆盖范围是已支持的重列表头和带注号的重述表头。基础表文解释仍复用现有模型协议，新增 Schema 约束驱动的是后续口径抽取与绑定。诊断采用固定规则和控制题，FIBO 继续提供待审核候选。

## 主流程真实轨迹修复

最新入口是 `scripts/run_feedback_pipeline.py`。它保留普通图谱和正文定义两路推理，在涉及报告口径的路径使用当前任务约束及可修复的函数。

```powershell
python scripts/run_feedback_pipeline.py --output outputs/feedback_pipeline_next
python scripts/run_feedback_pipeline.py --release outputs/feedback_pipeline_closed_loop/release.json --output outputs/feedback_inference_next
```

`configs/feedback_pipeline.json` 指定训练和推理财报及题目。训练阶段先探索表文，发现需要执行口径类问题时就将报告口径写入任务 Schema。从 Schema 生成的口径抽取结果与基础观测对齐后，真实 ReAct 请求模型自行选择单元格。口径路径的提示词要求先请求工具检查可比性，避免把模型自行选择弃答和工具边界混为一谈。运行时直接提交有引证的成功结果，遇到明确的口径拒绝则记录终止原因。Judge 从工具事件识别实际的混口径数值结果并生成补丁，再通过实际动作回放和新一轮模型推理验证。无可复现的工具故障时，写诊断状态并停止发布。

| 产物 | 用途及字段 |
| --- | --- |
| `formal_extraction.json` | `constraint` 是此次正式抽取用到的冻结约束。 `candidates` 按单元格给出 `value`、表头坐标 `anchor` 和是否必须有正文 `requires_paragraph`。 |
| `basis_validation.json` | `bound_observations` 是实际绑定到实例的观测条数，`issues` 记录抽取与绑定不一致、缺少必需依据或原文坐标错误。 |
| `training/baseline_function.json`、`training/functions.json` | 前者保存基础函数。后者保存既有路径清单和修复后的 `reporting_basis` 函数，`operations` 给出执行步骤。 |
| `training/baseline_traces.jsonl`、`training/repaired_traces.jsonl` | 两轮真实模型运行。 `trace.events[].action` 是模型选的调用，`observation` 是工具结果，`trace.execution` 是运行时最终提交的工具结果。`trace.terminal_decision` 记录直接提交或终止口径比较。 |
| `training/diagnosis.json` | `patch.trigger` 定位到实际案例和事件，保存调用、返回值和口径证据。`status` 说明是否接受补丁。 |
| `training/repair_replay.json` | `calls` 使用真实轨迹中的原操作和操作数，比较原答案与修复后的答案或失败原因。`gate` 记录是否成功拦截、保持原有通过案例并得到正确弃答。 |
| `inference/frozen_traces.jsonl`、`inference/frozen_evaluation.json`、`run.json` | 分别保存冻结运行的轨迹、评价和全流程汇总。 |

此版本的口径抽取由 Schema 控制允许的值、是否需要正文和缺证处理。表头布局检测仍是固定规则，基础表文解释继续使用已有模型协议。修复范围限于真实事件中返回数值的混口径调用。

## 单位与币种修复

单位阶段入口是 `scripts/run_monetary_feedback.py`，它继承上一轮冻结的 Schema 和口径函数，再增加金额单位约束与第二个校验算子。

```powershell
python scripts/run_monetary_feedback.py --output outputs/monetary_feedback_next
python scripts/run_monetary_feedback.py --release outputs/monetary_feedback_verified/release.json --output outputs/monetary_inference_next
```

`configs/monetary_feedback.json` 指定父发布包和三组人工构造的表格对照。每组控制表用 `headers`、`multipliers` 和 `amounts` 指定原文与数量级。对照在同一组操作数上比较修复前后。Freeze 的训练门禁同时检查这些对照和上一轮实际选择过的口径调用。推理侧使用一份与该发布包训练侧不同的原始 TAT-QA 财报。

| 产物 | 主要字段 |
| --- | --- |
| `training/schema.json` | `instance_constraints.monetary_unit` 规定允许倍率、哪些运算需要明确币种、裸美元符号和跨币种处理方式。 |
| `training/control_sources.json`、`training/control_graphs.json` | 保存可独立核验的人工对照源与实例图。观测的 `monetary_unit` 保存 `currency`、`currency_status`、`multiplier`、`multiplier_status` 和带坐标的 `evidence`。仅有裸 `$` 时币种为未知。 |
| `training/diagnosis.json` | `patch.trigger` 保存基础工具对币种未知的金额给出数值的实际对照调用、返回值和两个币种状态。 `patch.operator` 记录加入的单位校验算子。 |
| `training/function.json` | `operations` 按执行顺序保存口径核验、单位兼容性核验和底层查询或差值。单位证据支持同币种不同倍率时，在原已归一化数值上计算。 |
| `training/repair_replay.json` | `unit_controls` 记录三例前后响应，`reporting_basis` 记录两条原始口径调用的回归。失败时 `citations` 保留所选数值和相关币种、数量级或口径引文。 |
| `inference/traces.jsonl`、`run.json` | 冻结 Agent 的 `execution.steps` 记录实际执行步骤。运行摘要记录冻结校验值、控制回放和推理结果。 |

上一轮同口径经营利润案例的单位原文仅有美元符号，修复后会以币种未验证为由拒绝跨期差值。真正的混口径仍优先按口径原因拒绝，并引证说明段落。当前单位工具接入的是报告口径计算路径，其他问答路径仍使用已有运行时。本试点以任务 OWL 一致性和少量回放作为验收标准。

## 冻结单位版的真实财报评估

本轮从 TAT-QA 原始财报选出八题，包含两道原始标注题和六道手工核对的诊断题。口径与单位发布包固定，样本在运行前锁定。训练包中的表格不进入样本。

```powershell
python scripts/evaluate_monetary_real.py --output outputs/monetary_real_evaluation_next
```

| 产物 | 用途及字段 |
| --- | --- |
| `configs/monetary_real_evaluation.json` | `cohort` 标记样本类别，`operands` 记录用于事后对照的原值坐标，`unit_evidence` 和 `basis_evidence` 是人工核验的原文位置。原题通过 `order` 指定，其余题显式写诊断问题与答案或拒答。 |
| `manifest.json` | 锁定配置、发布包和语料文件 SHA-256，并记录上下文、题目和原题数量。 |
| `frozen/graphs.json`、`frozen/traces.jsonl` | 保存冻结版实际生成的图谱和工具轨迹。样本标注中的操作数只供评估，模型看到的是问题和实际运行时目录。 |
| `report.json` | 每题的 `source_evidence` 和 `graph_operands` 对照原文和实例。`tool_actions` 与 `execution_steps` 显示工具调用。`criteria` 分开记录答案或拒答、币种、拒答原因和引证。`diagnostic` 汇总主要失败位置。 |

诊断题按可核对的答案、币种、拒答原因和证据评分。该样本用于定位边界问题，部分财报出现在更早的专项评估中。分组成绩属于本次样本。

## 正文口径与带引证拒答回放

使用同一组八题、同一批原始表文和锁定的基础表文解释，重新构图并运行 ReAct。入口为 `scripts/replay_narrative_comparability.py`。通过所有回放门禁后才生成新 `release.json`。

```powershell
python scripts/replay_narrative_comparability.py --output outputs/narrative_comparability_next
```

| 产物 | 用途及主要字段 |
| --- | --- |
| `schema.json` | `instance_constraints.narrative_comparability` 配置允许的口径绑定类型、来源要求及显式绑定保留规则。 |
| `replay/comparability_audit.json` | `binding_kind` 区分同一指标定义与会计准则追溯对齐，`scope` 记录定义文字或适用准则，`cells` 给出绑定到的观测，`evidence` 保存原文坐标与引文。 |
| `replay/traces.jsonl` | `verify_prerequisites` 表示运行时核验明确要求的前提条件，结构化拒答位于 `trace.failure.cause`，证据位于 `trace.execution.citations`。ReAct 仍自行选择可比差值题的操作数。 |
| `report.json` | 每题的 `baseline_passed` 保存上一轮结果，`passed` 保存本轮结果，`cohorts` 汇总各类得分，`gate` 包括移除原文说明后的控制和指标作用范围验证。 |
| `manifest.json`、`release.json` | 记录父发布、原样本配置、基线报告与复用解释哈希，以及新 Schema 和运行资源。 |

当前覆盖明确陈述的净债务排除定义与有前后日期证据的 IFRS 16 完全追溯对齐。追溯绑定只支持在 IFRS 16 这一准则上比较。对于要求原报值或明确币种的题，只有能按原文行名和年度唯一定位观测时才生成带证据的前提拒答。

## 正文口径冻结推理与留出报告

`scripts/run_narrative_inference.py` 接受一个已发布的冻结包，从原始表文重新调用抽取、构图与推理。单份输入是 TAT-QA 形状的 JSON，包括 `table.uid`、二维字符串数组 `table.table`，以及包含 `uid`、`order`、`text` 的 `paragraphs`。问题通过 `--question` 传入，可以重复指定。程序忽略输入自带的题目或答案标注。

```powershell
python scripts/run_narrative_inference.py --input path/to/report.json --question "What is the restated amount?" --output outputs/narrative_raw_next
python scripts/run_narrative_inference.py --holdout configs/narrative_holdout.json --output outputs/narrative_holdout_next
```

| 产物 | 用途及字段 |
| --- | --- |
| `configs/narrative_holdout.json` | `inference` 是锁定样本，`development_config` 指向需排除的开发样本。`forbidden_binding` 指定某段正文不得绑定到的观测坐标。 |
| `answers.json` | 单份财报结果。`answer` 保存工具返回值，`failure` 保存失败原因，`citations` 是可核查的原文引用。 |
| `manifest.json` | 留出评估的发布、配置和语料哈希。`reused_source_interpretations` 为 false 表示本次从原文重新抽取。 |
| `inference/comparability_audit.json` | 记录实际生成的正文绑定，含 `binding_kind`、`paragraph`、`cells` 和 `evidence`。 |
| `report.json` | `first_failure` 标记最早有证据支持的失败环节。`scope_control` 独立检查不该受该段约束的观测是否存在且没有被绑定。`criteria` 另行检查答案、拒答原因、币种和引证。 |

留出隔离按表格 UID 和完整内容执行。不同表格仍可能来自同一发行人、共享脚注，或曾在早期专项中出现。本轮成绩适合定位布局与范围问题。

## FIBO 单项实例类型查询

运行入口是 `scripts/evaluate_fibo_ebitda_typing.py`。它从真实 TAT-QA 财报生成一次实例图谱，把同一组观测投影为两份 RDF，然后在本地文件上执行同一条 SPARQL 类查询。映射用 `rdf:type` 标注报告中的指标表达式，观测通过 `hasMetric` 关联表达式。金额仍是独立的观测。

```powershell
python scripts/evaluate_fibo_ebitda_typing.py --output outputs/fibo_ebitda_typing_next
```

| 产物 | 用途及字段 |
| --- | --- |
| `configs/fibo_ebitda_typing.json` | `mapping.target_class` 是审查过的 FIBO 类 IRI，`source_label`、`required_definition` 和 `excluded_labels` 控制适用条件。 `query` 指定年度和回放期望值。 |
| `mapping_review.json` | `ontology` 保存本地 FIBO 类定义、父类和 RDF 校验值。`source_proof` 保存表格标签及正文定义。 |
| `mapping_off.ttl`、`mapping_on.ttl` | 两份可查询的 RDF。`mapping_on.ttl` 新增类断言和原文证据三元组。 |
| `mapped_types.json` | `metric_iri` 是被分类的本地指标表达式，`target_class` 是 FIBO 类型，`table_label`、`definition_paragraph` 和 `evidence` 用于审计。 |
| `class_lookup.rq`、`report.json` | 查询模板和结果。`query_arguments` 提供年度与类 IRI。`fibo_class_query` 是开关对照，`local_label_controls` 验证原本可按标签查询的观测保留，`without_source_definition` 验证移除正文后映射不生效。 |

这里只验证一项人工核验的实例分类及其结构化查询能力。原冻结问答和留出数据继续保留，各自在原入口使用。

## FIBO 类查询的 ReAct 对照

`scripts/evaluate_fibo_react.py` 使用已保存的同一份源表文、实例图谱和两份 RDF，并核对它们与原类型映射实验一致。两组共享本地检索、精确标签查询、正文检索、结果提交和弃答。FIBO 组还可按审核过的类 IRI 和年度查询。两个组使用同一模型、同一系统提示和同一批问题，交替运行次序。问题的分组、正确答案、目标观测坐标和期望引证仅用于评分。

```powershell
python scripts/evaluate_fibo_react.py --output outputs/fibo_react_ebitda_next
```

| 产物 | 用途及主要字段 |
| --- | --- |
| `configs/fibo_react_ebitda.json` | `typing_run` 指定上一轮图谱和审核过的映射。`cases` 中的 `cohort` 区分直接点名、按定义描述和相似概念。 |
| `manifest.json` | 固定图谱、原文、RDF、配置和模型校验值。 |
| `traces.jsonl` | `trace.events` 记录真实模型动作、工具返回和提交。`trace.execution.tool` 保存最终选用的工具，`class_iri` 保存选中的 FIBO 类。 |
| `report.json` | `checks` 分开验证金额、实例与年度、引证。`class_attempts` 和 `selected_tool` 分别表示是否尝试类查询和最终是否采用。`near_miss_wrongly_used_class` 统计在相似概念题错误采用基础类结果的次数。 |

Agent 可提交所选工具结果自带的引证或已经检索到的段落。未出现过的坐标会被拒绝。该实验在同一份财报上比较两种工具配置，普通冻结问答入口仍保持原有的工具范围。

## 重述表头与脚注核验

`scripts/evaluate_restatement_headers.py` 从上一轮冻结版派生候选。解析器输出年份、重述标记和脚注编号，校验器再查找同编号段落，并验证可支持的期间及作用范围。候选发布也可以用 `run_narrative_inference.py --release` 加载。

```powershell
python scripts/evaluate_restatement_headers.py --output outputs/restatement_header_next
python scripts/run_narrative_inference.py --holdout configs/narrative_holdout.json --release outputs/restatement_header_final/release.json --output outputs/restatement_header_regression_next
```

| 产物 | 用途及主要字段 |
| --- | --- |
| `configs/restatement_header_revision.json` | `development_case` 指定用于修复的旧留出案例；`outside_layout` 和 `outside_lookup` 是另外两份原表验证。 |
| `schema.json` | `instance_constraints.restatement_headers` 指定表头扫描范围、脚注编号核验、整列与可比性判定。 |
| `header_controls.json` | 相同数值下交换表头位置、移除脚注、改错编号、改错脚注年份的实际结果。`audit.reason` 与 `result.citations` 分别记录拒答条件和引证。 |
| `raw_replay/restatement_headers.json` | `year`、`footnote_id` 是解析结果，`header`、`paragraph` 是证据坐标，`status` 区分已支持跨期比较、只支持重述列，以及未验证。图谱中的 `verified_year` 提供给工具的年度校验，期间标签仍保留原抽取值。 |
| `report.json`、`release.json` | 验收门禁和冻结版本。 `outside_bound_observations` 记录外部版式实际绑定的观测坐标。 |

单个明确标识的列可以有可验证的重述依据，跨期对齐还需要更完整的准则和日期证据。旧留出中的修复目标现在属于回归用例。


十题回归另有 `ordinary_route_control.json`，对预付款题固定同一张新抽取的图谱，记录父发布与新发布路径和计算结果，以及使用旧抽取图的对照。

## Schema 驱动的正文指标口径

`scripts/run_metric_scope.py` 增加按原表行标签、年度和金额核验的正文绑定。两期比较要求明确的可比表述、两期原文金额与有效年度表头。单指标重述只允许绑定说明中指明的行和年份。若基础抽取把该说明附到其他行，核验阶段会收窄直接证据链接和仅由该说明支持的范围维度。

```powershell
python scripts/run_metric_scope.py --output outputs/metric_scope_next
python scripts/run_metric_scope.py --release outputs/metric_scope_release/release.json --input path/to/report.json --question "Using the note, what is the restated amount?" --output outputs/metric_scope_raw_next
```

| 产物 | 用途及主要字段 |
| --- | --- |
| `configs/metric_scope_revision.json` | `base_snapshot` 是固定的开发图谱，`development_case` 指定口径对照题，`outside` 指定另一份 TAT-QA 原始报告及其正反问题。 |
| `schema.json` | `instance_constraints.narrative_metric_scope` 决定是否启用同指标可比说明与指定指标的年度重述绑定。 |
| `scope_controls.json` | `off`、`on`、`without_source` 分别记录关闭规则、启用规则和移除关键正文的同图谱对照。 |
| `raw_replay/metric_scope_audit.json` | `binding_kind` 区分可比差值与单指标重述，`cells`、`years`、`evidence` 给出实际绑定和对应原文，`out_of_scope_links_removed` 记录对模型证据链接的收窄。 |
| `report.json`、`release.json` | 原始财报回放、拒答证据、作用范围验收及发布清单。 |

当前支持的是已明确列示的英镑百万可比金额和命名指标的 IFRS 16 年度重述这两类证据。外部报告按上下文和表格内容隔离，这仍是小范围回放。

## 一次 Judge 修复的冻结消融

先运行 `scripts/run_feedback_pipeline.py`，在同一构建集中记录首轮真实 ReAct、诊断和补丁后的回放。再运行 `scripts/evaluate_iterative_refinement.py`，从同一次构建取首轮函数和已接受的修复后函数，核对两个注册表只相差 Judge 加入的一个口径校验算子。冻结两组后，从留出报告原文构建一次共享图谱，交替运行两组 ReAct。

```powershell
python scripts/run_feedback_pipeline.py --output outputs/iterative_refinement_next/construction
python scripts/evaluate_iterative_refinement.py --construction outputs/iterative_refinement_next/construction --output outputs/iterative_refinement_next/paired
```

| 产物 | 用途及字段 |
| --- | --- |
| `configs/iterative_refinement_holdout.json` | `inference` 锁定配对题，`cohort` 区分受支持的查询、拒答和普通题。`probe_cell` 只供固定调用测试使用。 |
| `first_round_release.json`、构建目录的 `release.json` | 首轮版和修复后版本。两个清单共享 Schema，仅函数注册表资源不同。 |
| `manifest.json` | `releases` 和 `shared_graph_digest` 记录两份冻结文件与同一批评估图谱的校验值。 |
| `holdout/*_traces.jsonl`、`holdout/*_evaluation.json` | Agent 自主选工具的真实轨迹和评分。 |
| `holdout/same_call_probes.json` | 固定调用请求和操作数后比较两版工具。它测量函数的行为，与 Agent 自主表现分别报告。 |
| `report.json` | `answer_or_refusal_correct` 汇总答案或拒答，`strict_with_evidence` 还要求有效的指定引证。`same_call_checks` 汇总固定调用验证。 |

这项消融只评估一次已实现的口径函数修复。留出表格与本轮构建隔离，部分问题依据更早的财报专项案例设计。

## 35 题构建与 15 题六组评估

`prepare_six_arm.py` 用固定随机种子锁定 35 道构建题和 15 道 TAT-QA test_gold 原题。两批财报从原始表文生成结构化解释。构建集中的四道诊断或控制题来自已核验的反馈实验。测试集含 5 道表格计算、3 道表文计算、3 道混合抽取及 4 道纯文本题。EBITDA 原题用于检验现有审核映射的实际可用性。部分财报曾在旧专项实验出现。

```powershell
python scripts/prepare_six_arm.py --output outputs/six_arm_35_15_next/prepared
python scripts/run_six_arm.py --prepared outputs/six_arm_35_15_next/prepared --output outputs/six_arm_35_15_next/run --workers 7
```

六组共用同一问答模型和测试问题。图谱组使用同一批图谱并保存其摘要。原始 ReAct 访问原表和原文。无组装组保留需要明确操作数的通用算子。无函数模块组保留图谱与正文检索。迭代消融组使用首轮函数，修复后组与它共享 Schema 和单位检查。FIBO 消融关闭已核验类查询，其他条件按完整组运行。

| 产物 | 用途及主要字段 |
| --- | --- |
| `configs/six_arm_35_15.json`、`prepared/inputs.json` | 记录样本分层、问题顺序、哈希和父发布。 |
| `train/requirements.json`、`train/schema.json` | 汇总本轮 35 题和训练表文中的要求和词汇，接续现有任务约束。 |
| `train/repair.json`、`first_release.json`、`refined_release.json` | 保存首轮轨迹触发的补丁、固定调用回放和两个冻结配置。 |
| `traces.jsonl` | 90 条预期配对轨迹，`arm`、`id`、`stratum` 为实验组、题目和分层，`em`、`f1` 为逐题官方分数。`trace` 保存工具动作、证据和错误。 |
| `report.json` | `results` 汇总每组的 EM、F1、失败统计和 FIBO 工具调用。`training` 汇总构建题的诊断得分。 |
| `manifest.json` | 固定模型、配置、语料、图谱、评分程序和上述冻结包的哈希。 |

测试 EM/F1 由本地 TAT-QA 官方评分脚本计算。归一化处理采用预测值与预测单位，参考答案的数量级仅在官方评分时读取。一次迭代只测本轮接受的口径函数补丁，FIBO 仅覆盖已核验的类。

若构建阶段完成、测试准备中断，可保留两份已冻结的构建结果，并用 `scripts/finish_six_arm.py` 继续测试。初次测试解释中一份报告的引文核验失败。该报告单独重试通过，同一份配置和原始表文继续用于所有组。

```powershell
python scripts/finish_six_arm.py --prepared outputs/six_arm_35_15/prepared --construction outputs/six_arm_35_15/run --output outputs/six_arm_35_15/paired_next --workers 7
```
