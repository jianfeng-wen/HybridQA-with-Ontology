# 12 题建图普适性验证

## 范围

样本：

```text
players:       1, 4, 19
clubs:         2, 14, 23, 34
competitions:  3, 6, 12, 15, 24
```

只执行 Source Units → Build → binding/path quality。复用已保存 Schema 和 Source Units
缓存，不执行 Compose、Agent、Repair、Judge，不把问题或 Gold 传给 Build。

## 严格关联类口径

关联类必须满足：

- 有两个参与者对象属性；
- 类主键至少包含一个参与者对象属性，或类没有独立主键。

`Club`、`Stadium`、`Team` 等以 data property 为独立主键的普通复合实体不再计入关联类
指标。该口径排除 3 个误判探针和 41 个普通复合实例。

## 汇总结果

| 指标 | 结果 |
|---|---:|
| Build 成功 | 12/12 |
| 保留 item | 2214 |
| 隔离 item | 13 |
| 隔离事实率 | 0.58% |
| critical 题 | 1/12 |
| critical 题率 | 8.33% |
| 关联类路径探针 | 9/9 |
| 路径探针通过率 | 100% |
| 关联实例数 | 157 |
| 完整关联实例 | 156 |
| 关联实例完整率 | 99.36% |
| 确定性 reification 兜底 | 0 |

关联类结构由新 Build 提示词直接生成，没有触发 shorthand reification 兜底。

## 唯一 critical 题：Q24

Q24 隔离 13 项：

| 问题 | 数量 |
|---|---:|
| 文本日期未转 ISO | 7 |
| 来源引文非逐字匹配 | 1 个实体及连带事实 |
| 缺少被引用 TournamentEdition 实体 | 5 |

示例：

```text
qualificationDate: "17 July 1994"
expected: datatype=date 的 ISO 表示

entity: Brazil defeated Australia in 1997 final
evidence quote 不是 intro 原文的逐字子串

object: COMP_ASIANCUP
expected class: TournamentEdition
actual: unresolved reference
```

Q24 的 `CompetitionTitle` 探针仍通过，因为 7 个实例中有 6 个完整；唯一缺 edition 端点的
实例由缺失 `COMP_ASIANCUP` 实体造成。

## 结论

底座已达到“可批量运行、关联结构总体稳定”的状态，但还没有达到完全无 critical 的冻结
标准。建议先做一次窄范围第二轮 Build hardening，只处理：

1. Schema datatype=date 的原文日期规范化；
2. 实体证据逐字校验失败的级联隔离策略；
3. 参与者端点的缺失实体定向修复或明确降级。

修复后先重跑 Q24，必要时再加 3～5 题控制样本。若 critical 率降到 0，再启动 Compose 的
specialization/adaptation 优化。

## 归档

`configs/question_archive_v1.json` 已登记 Q13 为
`corpus_unsupported_in_released_package`，`optimization_target=false`。批处理入口会拒绝
把已归档题目重新纳入优化目标集。

## 产物

- `outputs/build_generalization_12_20261212_v2/report_zh.md`
- `outputs/build_generalization_12_20261212_v2/results.json`
- `outputs/build_generalization_12_20261212_v2/common_issues.json`
