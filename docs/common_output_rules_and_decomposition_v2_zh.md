# 通用函数输出规则与 Repair-side 分解 v2

## 通用输出规则

### 1. 实体 label 受控 fallback

当声明的 string 名称/标签/标题属性为 null 或缺失时，`column_values`、`select_value` 和
`project_properties` 可以回退到当前图实体的 `label`。

约束：

- 只在函数输出层生效；
- 不修改 Graph data fact；
- 输出 `entity_label_fallback` 审计，记录 field、entity_id、effective 和 basis；
- 原 fact provenance 仍保留。

Q4 的 `stadiumName=null` 由此恢复为 `Ohene Djan Sports Stadium`。

### 2. 数值 null / 单位传播

- 未验证单位不能静默投影成 null。
- `project_properties/filter_numeric/column_values` 遇到 unverified numeric property 时抛出
  `UNIT_UNKNOWN`，包含 fact ID、reported value 和 unit。
- count-like 属性（population/count/capacity/attendance）如果源引文数值精确匹配，可绑定
  count multiplier 1，并保存 source evidence。

Q14 的 `cityPopulationValue=107458` 由此绑定 count 单位并恢复函数输出。

### 3. 名称表面形式

- 默认保留声明属性原值。
- 只有 entity.label 或 function.evidence 能确定性证明增加的是 `FC/CF/AFC/SC/AC/Club` 等
  club marker 时，才允许名称表面归一化。
- 输出 `name_surface_normalized`，记录 original、effective、added_tokens、source_id 和 quote。
- 不能根据 Gold、模糊相似度或外部知识补名称。

Q15 的 `Lusitanos` 根据函数原文证据归一化为 `FC Lusitanos`。

## common-fix 12 题端到端

| 指标 | 历史同题 | common-fix v2 | Delta |
|---|---:|---:|---:|
| EM | 0.2500 | 0.4167 | +0.1667 |
| F1 | 0.3250 | 0.4500 | +0.1250 |

逐题：

- 提升：Q3、Q23。
- 恢复到历史基线：Q4、Q14、Q15。
- 无新增退化。

Build 仍为 12/12、critical 0、路径 9/9。

## 确定性 Repair-side 分解

从已验证 pipeline 的稳定 entity_records 边界自动拆出 helper 和 downstream：

```text
Q3:  ClubWinnersCupTitle records → edition years
Q4:  Club records → home stadium name
Q14: City records → population
Q15: LeagueSeason records → defending champion
```

结果：

```text
函数级等价：4/4
downstream 准入：4/4
至少一个 specialization/adaptation：4/4
Agent 答案一致：4/4
baseline EM/F1：0.5/0.6
decomposed EM/F1：0.5/0.6
```

每个 helper 在对应 decomposed arm 中复用一次。没有出现新的歧义拒答差异。

注意：Q3 的两臂都因图内多年份而拒答；这是数据歧义，不是拆分失败。

## 冻结

新的 Build P0 v2 基线：

```text
outputs/build_p0_frozen_v2_20261212/baseline_manifest.json
```

round-trip Agent 指标已写入 baseline manifest。
