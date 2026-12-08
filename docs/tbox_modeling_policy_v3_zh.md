# TBox建模策略 v3

这次将四项要求接入独立v3入口。原始数据、本地qb.ttl、旧实验冻结S/F/G均保留。默认使用原35题训练选择；本次只对第9、21题做顺序TBox建模验证，没有重跑35题问答或15题测试。

## 1. 元信息与样例的边界

Analyze/Draft收到表格介绍、表头、全表行首标签、三行样例和关联文本。样例仅帮助理解表头意义、命名、domain/range和表格记录粒度。

Schema补丁仅允许类、对象属性、数据属性、约束四类TBox元素，不接受entities/data_facts/object_facts。程序额外拦截与样例值完全相同的新类/属性，以及含具体年份的类ID；这种词面检查不能识别所有变形，仍需要模型遵守语义边界。

实例仅在之后的Build阶段从当前题完整语料抽取。相同原始行后来可以作为完整语料的一部分被抽取，但不是Draft阶段创建的个体。Data Cube词表中对属性的组件角色声明、之后真实图导出的DataSet/DSD结构资源，不是把三行示例生成为业务个体。

## 2. 属性复用与等价

每轮先检查旧Schema。新属性必须声明稳定的semantic_role。静态检查使用：属性类别、domain、range/datatype、semantic_role。前三项语义要求由用户指定，属性类别进一步避免将对象属性和数据属性混在一起。模型负责判断角色含义、沿用已有角色名称；程序并不能仅靠字符串证明语义等价。

同一签名优先复用已有ID。确需保留来源属性时，用equivalent_properties明确列出等价属性；必须同domain、同range/datatype、同语义角色，且Data Cube角色一致。OWL实际导出owl:equivalentProperty，运行图会复制有来源证据的等价事实，并记录推导链。

旧Schema中的两组同名计数：

| 原属性 | domain | 判定 |
|---|---|---|
| nationWinnersCount、nationRunnersUpCount | NationPerformanceRecord | 国家赛事表现聚合 |
| recordWinnersCount、recordRunnersUpCount | IraqiClubWinRecord | 俱乐部联赛获奖聚合 |

各组内部冠军与亚军的语义角色不同；跨组同名属性domain不同。因此不能按当前规则直接合并或互相声明等价。

新的建模建议是：当来源粒度支持时，用“结果计数观测＋结果类别维度＋主体维度＋赛事/时期维度”表达。冠军和亚军是不同维度值，共用计数度量；国家与俱乐部范围仍需区分。这是改变观测建模方式，不是给不等价的旧属性强加等价关系。

第9题真实起草已生成observation_outcome_count，配合ResultCategory、Country、Competition维度。第21题的需求是历史队名及赛季比赛轮数，模型没有穷举该表所有背景统计列；不能据此声称旧35题所有指标已迁移。

## 3. 约束

新增支持exact_cardinality、some_values_from、all_values_from；保留min_cardinality、max_cardinality、disjoint_classes。要求原始证据与合理建模说明，不按配额凑约束，不将三行样例中的唯一性推广为全局规律。

| 约束 | OWL表达 | 含义 |
|---|---|---|
| exact_cardinality | owl:cardinality | 恰好指定数量 |
| some_values_from | owl:someValuesFrom | 至少关联一个指定类别对象 |
| all_values_from | owl:allValuesFrom | 如果存在关联，其对象必须属于指定类别；不要求关联存在 |
| min/max_cardinality | owl:min/maxCardinality | 至少/至多指定数量 |
| disjoint_classes | owl:disjointWith | 两个类不能共享实例 |

HermiT校验Schema一致性和不可满足类。另有闭世界抽取检查：例如图中缺少“恰好一个主体”，会记录constraint_issues，阻止该候选函数被采纳。不会为了满足存在约束伪造对象。OWL开放世界允许未知值，所以“逻辑一致”和“抽取完整”分开报告。

本次两轮实际生成4条exact_cardinality，仍都是数量1；与旧max1相比增加了存在要求，但不代表已经学到丰富约束。some/all/disjoint等能力已实现和验证，真实数据中是否生成取决于证据。HermiT通过也不能保证这些建模选择语义上正确。

## 4. 本地RDF Data Cube

只读取D:/研究生/知识图谱/数据集/qb.ttl，记录SHA256，不下载、不沿imports联网。

- 观测类：本地类通过rdfs:subClassOf复用qb:Observation。
- 度量：数值属性声明为qb:MeasureProperty。
- 维度：主体、时间、指标类别等声明为qb:DimensionProperty。
- 附加属性：单位等声明为qb:AttributeProperty。
- 人物、球队、城市本身不改成观测；年份和ID不能仅因是数字就变成度量。
- 实际图的Turtle导出按具体观测类生成DataSet、DataStructureDefinition和组件定义，并将真实观测接到DataSet。JSON图仍保留本地实体和事实表示，Data Cube结构资源在RDF导出层产生。

这里只实现基本结构和声明，不宣称完成Data Cube规范的全部完整性约束或SHACL校验。

本地完整词表与任务TBox合并导出，不删除其中的元建模关系。Owlready2加载这种属性/类元建模时出现metaclass conflict，因此v3通过本机HermiT.jar的命令行直接推理，保留stdout/stderr。测试证明合法Schema通过、exact1与max0冲突时Record成为不可满足类。

## 代码入口

| 文件 | 作用 |
|---|---|
| scripts/run_hybridqa_function_v3.py | 完整v3训练/回放/推理入口，保留R、S/G/F和联合修复流程。 |
| scripts/run_tbox_modeling_pilot_v3.py | 只跑训练题的需求分析、起草、OWL校验；不生成业务实例和答案。 |
| scripts/audit_schema_policy_v3.py | 只读检查旧Schema同名属性、domain及约束分布。 |
| src/fibo_hybridqa/schema_policy_v3.py | 扩展Schema/补丁、样例边界、去重与等价校验、本地QB读取、实例约束检查。 |
| src/fibo_hybridqa/requirements_v3.py | 将扩展Schema接入需求起草/修复契约。 |
| src/fibo_hybridqa/owl_export_v3_policy.py | 导出实际OWL公理和图的QB结构。 |
| src/fibo_hybridqa/reasoner_policy_v3.py | 本机HermiT直接校验，避开Python加载冲突。 |
| src/fibo_hybridqa/graph_policy_v3.py | 等价属性事实推导和实例约束诊断。 |
| src/fibo_hybridqa/acceptance_policy_v3.py | 约束诊断未解决时不采纳候选函数。 |
| prompts/function_pipeline_hybridqa_v3 | 各阶段提示词；保留v1/v2提示词。 |

## 新字段

Schema仍有classes、object_properties、data_properties、constraints四个数组，没有引入ABox字段。

| 字段 | 含义 |
|---|---|
| classes[].qb_class | Observation或DataSet，表示继承哪个QB类；null表示普通领域类。 |
| 属性.semantic_role | 属性的稳定语义角色名称，用于同domain/range下的重复检查。 |
| 属性.equivalent_properties | 同义属性ID列表；通常为空，优先直接复用已有ID。 |
| 属性.qb_role | measure、dimension、attribute或null。 |
| constraints[].kind | 六种支持的约束类型。 |
| constraints[].filler_class | some/all约束关联对象的类；不是具体个体。 |
| constraints[].count | min/max/exact的数量。 |
| constraints[].class_id / property_id / other_class | 被约束类、关联属性、与之互斥的类。 |
| 图.equivalence_derivations | 等价属性推导记录：fact_id新事实、source_fact_id原事实、rule规则、predicate目标属性。 |
| 图.constraint_issues | 闭世界检查结果：entity_id、constraint_id、kind、found_distinct_values、mode。 |
| repair_gate.constraint_issues | 候选图未解决的约束诊断；有内容时function_status=pending。 |
| manifest.local_qb | 本地路径、词表摘要、命名空间、词表说明。 |
| implementation.local_qb_sha256 | 将本地词表版本固定到实验协议。 |
| logical_validation.backend / stdout / stderr | 实际推理后端与原始输出。 |

schema_audit.json中label_collisions列出同名属性；focus仅列winners/runners-up重点组；decision说明保留不同domain还是仍需语义审核；automatic_merge_performed=false表示审计没有改Schema。constraint_kinds为约束种类计数，all_constraints_max_one检查旧约束是否全部max1。

modeling_pilot/summary.json中rounds是两轮的采纳状态、Schema规模和约束类型；qb_roles统计组件角色；qb_observation_classes列观测类；没有EM/F1，因为没有做问答。

## 运行

```powershell
# 默认只验证训练第9和21题的TBox建模
& D:/conda_envs/envs/fibo-hybridqa/python.exe scripts/run_tbox_modeling_pilot_v3.py

# 完整35题训练入口；本次尚未执行
& D:/conda_envs/envs/fibo-hybridqa/python.exe scripts/run_hybridqa_function_v3.py --stage train
```

默认v3训练产物为outputs/hybridqa_football_tbox_v3/train。真实两题TBox产物为outputs/hybridqa_football_tbox_v3/modeling_pilot/schema.json及schema.owl；这两份是小规模建模结果，不是35题训练后的冻结版。
