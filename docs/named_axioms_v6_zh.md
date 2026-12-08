# Schema 公理扩展：实现与字段说明

更新日期：2026-12-08。

本次打通三类能力：互逆关系、子属性和等价类、描述和证据注释。它们接入当前 HybridQA v6 的 Schema、起草/修复、OWL 导出校验、构图和函数执行。没有修改历史实验文件，也没有重跑付费模型实验。

## 1. 四个环节具体做了什么

| 环节 | 实现 |
|---|---|
| Schema | 新增下述三个默认空列表字段；检查引用、属性种类和类型兼容。旧 Schema 缺少这些字段时按空列表处理。 |
| 起草与修复 | Draft/Repair 输出结构包含新字段；Draft、Repair、Build、Compose、Judge、Agent 六类提示词统一说明语义、证据要求和诊断方式。模型可以提出和更新声明，并非预置足球本体。 |
| OWL 与校验 | 导出 `owl:inverseOf`、`rdfs:subPropertyOf`、领域类的 `owl:equivalentClass`；描述和来源写入注释；沿用训练流程的真实 HermiT 一致性和不可满足类检查。 |
| 图谱与执行 | 构图后补齐已声明公理能推出的事实；函数入口和算子分发也应用相同闭包。支持公理连续组合，去重后停止。等价类作用于类型检查、查询、继承主键和类型导出；不合并实体。 |

## 2. Schema 新字段

| 位置与字段 | 含义 | 示例 |
|---|---|---|
| `classes[].equivalent_classes` | 与当前类含义完全相同的其他类 ID | `FootballClub` 声明 `["Club"]`；只有定义确实相同时才适用 |
| `object_properties[].inverse_properties` | 与当前对象关系互逆的关系 ID | `club_home_ground` 声明 `["stadium_home_of"]` |
| `object_properties[].superproperties` | 当前对象关系的上级关系 ID | “主场”关系是“使用场馆”关系的特例 |
| `data_properties[].superproperties` | 当前数据属性的上级属性 ID | “正式名称”是“名称”的特例 |

上述字段单侧声明即可生效：互逆和等价类会双向解释；子属性仅从子推父。所有字段默认 `[]`。更新既有元素时仍使用完整 upsert；若省略旧声明，该字段会按空列表处理，因此模型应保留仍有效的声明。

验证采用保守策略：互逆关系必须是对象属性，且两端类型反向兼容（相同或等价）；子属性必须同种类，子属性两端是父属性两端的兼容子类。数据子属性还要求数据类型、数值角色、期间路径与比较口径一致，避免补出含义不同的数值。不能只凭标签相似、样例重叠或两端方向相反就建立声明。

已有字段继续保留：`description` 是定义说明；`evidence` 是原文依据；`origin` 表示原文明确表达或建模推断。它们现在也作为导出公理的注释依据。当前没有另设逐条公理独立证据字段：声明沿用所属类/属性的证据，模型应使这些证据支持新增声明。

## 3. 如何在实例图中体现

假设原图只有：

```text
Lambert Park — stadium_home_of → APIA Leichhardt Tigers
```

若 S 已声明它与 `club_home_ground` 互逆，程序补出：

```text
APIA Leichhardt Tigers — club_home_ground → Lambert Park
```

原始关系保留，新事实保留相同的原文证据，并记录推导来源。只补逻辑后果，不创造原文中没有的实体、名称或年份。等价类不会把两支球队合成一支；子属性不会由宽泛关系反推具体关系。

实例图新增字段：

| 字段 | 含义 |
|---|---|
| `axiom_derivations` | 新补出的关系/属性事实的推导记录 |
| `axiom_derivations[].fact_id` | 新事实 ID |
| `axiom_derivations[].source_fact_id` | 直接作为前提的事实 ID；可能也是推导事实，可沿链回溯 |
| `axiom_derivations[].rule` | 使用的规则：`owl:inverseOf`、`rdfs:subPropertyOf`、`owl:equivalentProperty` |
| `axiom_derivations[].schema_ids` | 该步涉及的两个属性 ID，对应 Schema 中的声明 |
| `axiom_derivations[].predicate` | 推导得到的属性 ID |
| `class_assertions` | 等价类与父类产生的附加类型断言 |
| `class_assertions[].entity_id` | 原实体 ID |
| `class_assertions[].class_id` | 可推出的类型 |
| `class_assertions[].source_class_id` | 原始抽取类型 |
| `class_assertions[].rule` | 类型推导规则说明；具体路径可结合 Schema 的 `parents/equivalent_classes` 回溯 |

原实体 `class_id` 不变。已有 `equivalence_derivations` 字段保留，兼容旧记录；它只列等价属性推导。数值事实的值和单位原样保留，不做隐式换算。

## 4. OWL 中如何体现

```text
club_home_ground owl:inverseOf stadium_home_of
officialName rdfs:subPropertyOf name
FootballClub owl:equivalentClass Club
```

- `rdfs:label`：名称。
- `rdfs:comment`：`description` 中的定义。
- `s:origin`：原文明确表达还是建模推断。
- `s:sourceEvidence`：JSON 字符串，内部包含 `source_id` 与 `quote`。
- `owl:Axiom` 注释节点：通过 `annotatedSource/annotatedProperty/annotatedTarget` 指向被注释的公理，并保存上述说明和依据。

注释帮助人和 Agent 理解定义，不产生逻辑事实。HermiT 检查逻辑一致性，也不能证明原文抽取完整。

## 5. 验证及示例文件

命令：

```powershell
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/demo_named_axioms_v6.py
```

生成目录：`outputs/named_axioms_v6_demo/`。

| 文件 | 用途 |
|---|---|
| `schema.json / schema.owl` | 人工构造的通用小例子，展示新字段和 OWL 表达，不是训练结果 |
| `graph_before.json / graph_after.json` | 推导前后的图，用于比较新增事实和追踪字段 |
| `graph.ttl` | 含推导关系及附加类型的 RDF 实例图 |
| `logical_validation.json` | 小例子的真实 HermiT 报告；`status` 是状态，`consistent` 是一致性，`unsatisfiable_classes` 是不可满足类，`stdout/stderr` 是原始输出 |
| `historical_q008/schema_with_manual_inverse.json` | 历史最终 S 的副本，仅手工添加第8题所需互逆声明，其他新字段采用默认空值 |
| `historical_q008/graph_with_entailments.json` | 在历史重构图副本上补出逻辑后果的图 |
| `historical_q008/schema.owl / graph.ttl` | 第8题示范的 OWL 与 RDF 导出 |
| `historical_q008/logical_validation.json` | 第8题修改后 Schema 的真实 HermiT 报告 |
| `historical_q008/comparison.json` | 相同函数、参数和原始重构图的前后结果 |

`comparison.json`：`function_id/parameters` 是固定函数和参数，`before/after` 是前后执行记录，`trace` 是算子轨迹，`source_hashes/source_files_unchanged` 证明历史文件未改，`model_calls=0` 表示没有模型调用，`manual_demonstration_not_learned_or_rescored=true` 表示这是手工离线示范。

第8题示范：补声明前失败，补声明后返回 **1954**，修改后的 OWL 通过 HermiT。没有修改函数或重构模型输出，没有修改历史分数。它证明执行接通，不证明模型已经能自行学出正确声明。

新增测试：`tests/test_named_axioms_v6.py`，覆盖合法/非法声明、增量补丁、单侧双向声明、连续推导、幂等、来源追踪、数值单位保留、冻结函数实际执行、OWL 注释与类型导出、HermiT 正例和矛盾反例。

## 6. 代码位置与边界

- `src/fibo_hybridqa/schema_policy_v6.py`：Schema 字段和验证。
- `src/fibo_hybridqa/sequential_schema_v4.py`：共享类型判断支持命名类等价；旧 Schema 无声明时行为不变。
- `src/fibo_hybridqa/graph_bindings_v4.py`：等价类型可继承已有主键声明。
- `src/fibo_hybridqa/graph_policy_v6.py`：实例事实闭包、附加类型与推导记录。
- `src/fibo_hybridqa/oak_runtime_v6.py`：冻结函数和基础算子调用使用上述闭包。
- `src/fibo_hybridqa/owl_export_v4_policy.py`：正式公理、注释、附加类型导出。
- `prompts/function_pipeline_hybridqa_v6/`：六类提示词末尾的 `V6 NAMED AXIOM CONTRACT`。
- `scripts/demo_named_axioms_v6.py`：离线验证与示例生成。

这是一组明确支持的命名公理规则，不是把完整 OWL 推理器搬进 JSON 执行器。未新增属性链、传递性、功能性或复杂类表达式等功能。无原始事实时，不能仅靠本体公理恢复遗漏的语料内容。后续仍需在独立输出目录做模型端小规模训练，验证模型提出声明的质量，再考虑重跑35/15实验；已冻结旧实验的代码/提示词摘要不能冒充新版。
