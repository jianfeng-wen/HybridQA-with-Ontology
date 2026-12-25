# Schema 继承兼容性与函数时间条件检查

这两项检查接入 v6 批次流程，不含题号、球场名称或固定答案规则。前者保护 Schema 修订前已允许的参与者类型，后者检查时间条件是否真正影响函数输出。它们不能替代语义评审，也不证明抽取完整。

| 检查位置 | 检查内容 | 失败后的行为 |
| --- | --- | --- |
| `schema_policy_v6.patch_schema` | 对保留的对象关系检查 domain、range，对数据属性检查 domain；端点或既有继承层次变化时，检查旧 Schema 接受的所有类在新 Schema 中是否仍可接受 | 拒绝该补丁，保留原 Schema，错误反馈给模型 |
| 函数组合前 | 独立调用主模型，从问题、Schema、带来源的时间属性事实提取各题需要的时间条件，不提供标准答案和函数程序 | 条件保存为 `temporal_task_contract.json`；无法表达的时间推理显式标记 unsupported |
| 函数静态检查 | `temporal_conditions` 必须对应真实 `filter_categorical` 步骤，类、属性、值和 exclude 一致，筛选结果必须处于输出数据路径上 | 拒绝虚假声明、无效分支或并入未筛选记录的候选 |
| 函数实际执行 | 筛选输入的时间字段与 G 核对；输出记录必须满足条件；后续步骤不能重新引入同类的被排除记录 | 执行失败，轨迹保留错误；成功则产生 `temporal_checks` 回执 |
| 函数准入测试 | 回执必须落实该题独立推断出的时间条件，不能仅靠最终值碰巧正确通过 | 候选局部修复，未通过的函数不按成功调用计入任务覆盖 |

## Schema 的例子

原有 `owns: Owner → Asset`，其中 `Vehicle` 是 `Asset` 的子类。修订为 `owns: Owner → Thing` 时，仅新增名为 Thing 的类不算扩大范围；必须有 `Asset → Thing` 的真实继承路径，才能继续接受 Asset、Vehicle。等价类路径也按现有类型推导处理，但不能为了通过检查随意声明不相关类等价。

即使 range 文本没有变，删除 `Vehicle → Asset` 也会使旧 Vehicle 失去合法性，因此同样拒绝。检查保护的是 Schema 中已有类型的可替代性，不只抽查当前图里的少数实例。真正改变关系含义或缩小范围需要新的谓词或另行设计显式迁移，不能把重建图当作兼容性证明。

审计字段包括 `previously_accepted_types`（旧范围接受的类）、`incompatible_types`（新范围不再接受的类）、`passed`。初始 Schema 草案保存 `schema_compatibility.json`，成功的批次修订保存 `schema_revision_compatibility.json`。`instance_semantics_verified=false` 表示此检查不判断业务语义是否合理。

## 函数的例子

假设 Appointment 有 `status` 时间状态属性，A 的值为 active，B 为 ended。任务要求查询 active 的记录，则函数先取得记录，再按真实 `status` 筛选，最后提取名称。声明可以写成：

```json
{"step_id":"active_records","class_id":"Appointment","property_id":"status","values":["active"],"exclude":false}
```

其中 status 必须是当前 Schema 中已有、标记为时间语义的数据属性，声明还须与真实筛选参数一致。常量需遵守既有 `fixed_filters` 的来源和可移植性检查，日期应使用有类型参数。筛选成功的回执记录输入数、符合条件数、实际保留数和排除数。若后续通过共同参与者又找回 B，则触发 `TEMPORAL_SCOPE`；若直接返回筛选前的名称，则在静态数据流检查中拒绝。

程序会自动发现 `filter_categorical` 中使用 Schema 时间属性的筛选；省略声明时，从实际参数和属性 domain 生成检查计划，回执标记 `inferred_from_program=true`，不能借此跳过执行核验。显式声明允许进一步约束记录类。它们不会自动改变模型的任务解释，若任务分析漏掉隐含时间含义，仍需另外诊断。

独立任务条件和函数自身声明各有作用：前者防止生成函数时直接漏掉时间需求，后者允许执行器核对程序确实执行了它。前者仍由模型判断，`intent_semantics_verified=false`；执行回执的 `verified=true` 仅表示已核对程序行为，`semantics_verified=false` 不声称已证明自然语言意图正确。

## 当前范围

v1 支持时间状态、规范时间值的成员筛选、排除和精确相等，识别 Schema 的 `temporal_*` 语义角色及 date/dateTime 数据属性。缺失的时间事实不会因排除条件而被当作匹配，歧义多值会被拒绝。时间区间包含、早于/晚于、精度与模糊修饰比较尚未实现，不能声称已有通用时间推理引擎。

数据流检查是保守机制：支持现有记录、ID、关系遍历、投影和集合算子的明确数据载体路径；不会自动证明任意 `query_bindings` 或 `calculate` 中的时间逻辑。跨来源时间连接校验保持原规则，本轮未放宽证据要求。
