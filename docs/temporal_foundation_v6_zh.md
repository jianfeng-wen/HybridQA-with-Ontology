# 通用时间基础模块 v1

## 当前扩展：业务建模与时间角色

基础词汇仍保持 `temporal-foundation-v1` 原样，新增 `domain-time-roles-v1` 接口，不改写历史 Schema。模型可在业务实体或记录上声明对象属性：`semantic_role="temporal_role:<业务角色>"`，值域复用 `TimeCore_TemporalPosition/TemporalInterval`。因此普通实体可直接有成立时间，历史记录可同时有决定时间、计划发生时间等；它们不再被强制合并成一组有效期。原有 QualifiedFact 的简单有效期和来源相对状态接口继续支持。

Schema 生成与修复先识别表格行和文本断言的粒度、属性归属、实体与历史记录的拆分，再返回 `modeling_decisions`。声明包含类的种类、粒度、拥有的业务属性、历史归属与替代关系、时间角色及当前值策略。程序检查声明引用、属性归属、历史关联和时间角色是否与 S 一致，不声称形式证明第三范式。世界知识仅提供建模假设，不能作为实例证据；表头不是最终属性归属的保证。

身份用途只在 Schema 数据属性的 `semantic_role` 中声明一次；`modeling_decisions` 不再输出或核对重复的 `identity_properties` 清单。旧提案若带有该字段，读取时忽略，不修改其属性定义或主键候选。建模说明保留 `key_candidates`（完整属性路径组、global/source 范围及理由）和未解决的 `identity_limitation`。实体是否有身份描述属性，直接依据 Schema 中适用于该类（含继承）的数据属性判断；关联、事件及历史记录不必为满足清单而编造姓名或编号。语料中的名称、编号等使用显式数据属性，角色为 identity_name/identity_identifier/identity_alias/identity_descriptor；label 只供展示和检索。命名描述符不自动构成唯一键。正式键选择仅允许选择一组完整 global 候选，source 候选不写入用于跨来源合并的 primary_key，复合键不能只选一部分；未知身份不强造键。图质量检查会拒绝只有 label、缺少已声明身份描述事实的实体，对有描述符但无合并键的实体报告 warning 并保留 source_local 身份。候选范围及唯一性的语义仍需证据和后续数据验证；此次不新增无键实体的自动语义对齐器。

`temporal_bindings` 可增加 `property_id`，将需求绑定具体角色；同一需求可有多个不同角色。直接实体时间不要求生成额外日志类。图校验按每个主体、每个角色分别检查时间值及来源。同一角色默认允许多值或多段区间，不再附加单值上限；业务类明确声明 `max_cardinality` 或 `exact_cardinality` 时才检查其数量上限，并支持继承。分段时的数量下限仍属于完整性诊断，避免后续段尚未补齐就误拒。区间保留各自端点、精度及孤立节点检查，不能把不连续的效力期合成一个连续区间。原文没有修改历史时，不自动创建版本；原文的决策时间不当作系统入库时间。当前值派生策略是设计声明，本次不新增自动选最新版或维护冗余当前值的投影执行器。

分段验收现在检查全部时间连接与值错误，并把错误反馈到本段重试；复用实体时合并新增证据。表格证据由源适配器生成 `temporal_source_groups`，支持同一数据行的主体单元格、时间单元格共同取证，合图保留该元数据；模型不能在原始抽取响应中自行声明行分组。表头不算数据行，跨行和跨正文不因数值相同而合并。正文复用时间值仍需保留该正文的时间原文证据。同行或同段仅证明来源结构兼容，不能证明日期角色在语义上一定正确。

对模型已输出且来源校验通过的断言，程序可补全其证据投影：参与者边支持所属记录存在；时间边的原文引文逐字包含已有 rawText 时，可为该 rawText 补充同一引文。补全不新增实体、日期、角色或替代关系，无法逐字核验就不补充；`parts/NNN/graph.json` 中的 `temporal_evidence_completion` 记录每项新增证据及其来源事实 ID。这个操作不证明模型选对了记录身份或时间角色。

下面的“本次实现”和早期小样例数据描述原 v1 实验；关于“所有时间必须属于 QualifiedFact”及禁止私人时间连接的规则，以本节命名角色接口为准。新版仍拒绝无明确角色的平行时间体系。结构检查不能判断同一来源中的两个角色是否被语义互换，时间比较和模糊区间推理也不在此次实现范围内。

## 本次实现

新批次训练在需求分析前加载固定时间模块，模型只生成业务扩展。模块位于 `src/fibo_hybridqa/temporal_foundation_v6.py`，版本为 `temporal-foundation-v1`；共享提示升级为 v2。此次没有调用模型 API，没有重跑五题实验。

| 系统固定内容 | 用途 |
| --- | --- |
| `TimeCore_QualifiedFact` | 通用事实记录基类，不能直接实例化；模型生成的名称使用、任职、成立事件等记录可继承它 |
| `TimeCore_TemporalPosition` | 一个时间表达，保留原文及可选规范值 |
| `TimeCore_TemporalInterval` | 使用区间，允许一个端点未知 |
| `TimeCore_validAt / TimeCore_validDuring` | 业务事实记录连接时间位置或区间；数量上限由业务 Schema 显式约束，不默认限制为一个 |
| `TimeCore_beginning / TimeCore_end` | 区间连接起止位置；每端最多一个，至少有一个已述端点 |
| `TimeCore_rawText / normalizedValue / precision / modifier` | 时间位置的原文、字符串规范值、精度和修饰；规范值存在时必须有原文和匹配精度 |
| `TimeCore_status` | 记录的来源相对状态；只有“当前”状态时不要求虚构日期 |
| `TimeCore_timeText` | 业务记录上的原文有效时间短语；一旦填写，就必须有对应的时间连接 |

系统定义使用独立的 `origin=system_definition` 和 `system:temporal-foundation:v1` 来源。只在 Schema 校验期间提供可信模块文档，不放进业务语料，也不能用来支持实例事实。模型不能改写、移除、等价替换基础定义，或给基础时间类添加限制。

模块是项目原生的轻量表达，参考时间位置/区间和关系记录化思路，没有导入完整 OWL-Time 本体。本阶段使用原生程序校验，没有宣称实现完整 SHACL 约束集或通用时间推理。

## Schema 如何接入

| 环节 | 新增检查 |
| --- | --- |
| 需求分析 | 模块启用时，每项需求必须显式给出 `temporal=true/false`，标记是否需要有效时间或来源相对状态 |
| Schema 提案和修复 | 对已声明覆盖的时间需求，提交 `temporal_bindings`：需求 ID、业务记录类 ID、`point/interval/status` 类型 |
| 接入检查 | 记录类必须继承 `TimeCore_QualifiedFact`，并具有业务参与者属性；固定继承接口提供时间路径 |
| 防止结构漂移 | 拒绝平行的 temporal 角色属性、私人时间连接、旧 `nameAliasValidFrom/To`、修改基础类定义或添加基础类约束 |

例如 `Employment` 继承基类，模型声明 `employee → Person`、`employer → Organization`，即可继承 `TimeCore_validAt` 等接口，不必重新设计一套任职时间属性。

`batch_requirements_v6.py` 保存 `temporal_schema_integration.json`。覆盖声明不再只绑定一个孤立时间类；明确标记的时间需求要接到具体业务记录。模型仍可能误判需求是否涉及时间，这不是自然语言需求完整性的证明。

## 构图如何校验

| 检查 | 处理 |
| --- | --- |
| 时间是否属于具体事实 | 时间位置必须由业务记录直接到达，或经记录的区间及端点到达；孤立位置、孤立区间、无参与者的记录被拒绝 |
| 有原文时间却没连边 | `TimeCore_timeText` 存在但没有 `validAt/validDuring`，拒绝；连接的时间原文必须出现在该记录的时间短语中 |
| 格式与数量 | 检查原文、规范值、精度、修饰、状态及日历合法性；检查业务 Schema 声明的时间数量上限，拒绝单个区间重复端点等 |
| 来源兼容性 | 记录、业务参与者边、时间及时间路径需要有共同语料来源；原文时间必须能在自己的引用中找到 |
| 起止顺序 | 仅在年月日精度相同、没有模糊修饰时，检查明显的开始晚于结束；不进行跨精度或模糊区间推理 |
| 隔离与合图 | 被隔离的时间事实仍会阻塞质量门禁；分块失败不能因为合图丢失诊断而消失 |
| 原文没有时间 | 允许不连接时间；未知结束时间不等于当前有效，也不补造日期 |

检查接入 `graph_quality_v6.py`，失败会阻止内核准入。批次构图保存 `temporal_foundation_audit.json`，包含时间连接错误；`graph_quality.json` 还保留失败来源分块。原有值格式审计仍保存为 `temporal_profile_audit.json`。

## 小样例验证

此次使用人工构造的通用场所、名称使用和任职样例，没有使用五题答案。

| 样例组 | 验证结果 |
| --- | --- |
| 年、月、完整闰日、模糊月份、未知结束、无时间、只有当前状态、未解析原文 | 8 个正例均被接受，不补造日期或状态 |
| 孤立时间节点、时间短语漏连、来源不兼容、非法日历、用系统定义冒充事实证据 | 5 个反例均被拒绝 |
| 额外回归 | 覆盖固定模块篡改、Schema 缺接入、反向区间、任职复用、ID 规范化及合图后连接保持、分块错误传播等 |
| 验证规模 | 33 项时间基础模块测试；完整 744 项测试、P0 回归通过；HermiT 检查通过 |

本机可查看 `outputs/temporal_foundation_smoke_20261225_135255/summary.json`，以及各样例的 `schema.json`、`graph.json`、`graph.ttl` 和检查报告。这是结构用例验证，不是问答准确率。

后续另行开展的真实模型验证见[第2题 API 复测](question2_timecore_api_v6_zh.md)：固定模块保留、候选 S 通过接入和逻辑检查，但两轮均未通过图质量门禁，函数未入库，Agent 弃答。不要将上述小样例通过等同于完整问答流程通过。

复核命令：

```powershell
python -m pytest tests/test_temporal_foundation_v6.py tests/test_temporal_profile_v6.py tests/test_batch_pipeline_v6.py -q
```

## 当前边界

程序保证的是已输出结构、声明和证据兼容性，不保证模型读全语料，也不能证明同一段原文里的时间一定挂在语义正确的事件上。`semantics_verified=false`、`source_coverage_verified=false` 明确保留。真正需要跨来源联合取证的时间连接，目前会因缺少共同来源被拦截待复核，尚未实现显式来源对齐证明。

历史 Schema 不自动加入模块或迁移；旧图和旧实验成绩不改写。后续若要迁移旧内核，应单独设计迁移和重建流程。本次也没有实现生成过程中的循环重复检测、通用时间比较算子或重新测量问答效果。
