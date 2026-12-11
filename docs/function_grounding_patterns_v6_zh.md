# 函数 Grounding 模式 v6

本实现不新增 `FunctionPlan`，`FunctionDef.steps` 仍是唯一执行定义。
论文中的三种 grounding 方式作为编排模式、诊断和测试口径存在。

## 三种模式

- specialization：一个实质算子，业务字段/关系/聚合方式固定，查询值仍使用参数。
- adaptation：一个实质算子加字段提取、ID 转换或格式 helper。
- pipeline：两个或更多实质算子形成真实图路径。

## 算子分类

Helper whitelist：

```text
select_ids
project_properties
column_values
select_value
format_values
text_span
```

其余算子均为实质算子，包括 lookup、traverse、filter、aggregate 和 calculate。
`select_value` 仍必须在 cardinality 为 1 时工作，不能用于隐藏歧义。

## entity_records

`entity_records` 参数必须声明 `class_id`，不能声明 query slot。运行时检查：

- 输入为记录列表；
- 每条记录有 `id/type/properties`；
- ID 存在于当前图；
- type 与当前图 class 一致；
- class 满足参数约束和继承关系；
- `_support_ids` 传入下游 provenance。

`output_kind=records` 输出同一类中间实体记录，必须设置
`answer_ready=false`。Agent 使用 `$result` 将上游记录直接绑定给下游：

```json
{"hotels": {"$result": "result1"}}
```

## 软审计

`function_semantic_audit.json` 为每个函数增加
`grounding_observation`：

```json
{
  "pattern": "pipeline",
  "substantive_operators": ["lookup_entities", "filter_numeric"],
  "adapter_operators": [],
  "suggestion": "PIPELINE_COULD_SPECIALIZE_WITH_ENTITY_RECORDS",
  "heuristic": true,
  "affects_catalog_admission": false
}
```

同时保存 `function_grounding_summary.json`，用于离线统计模式分布，不参与准入。
