# Build 快照、工程指标与歧义策略 v1

## Build 快照绑定

新增 `build_snapshot_v6`：

- 从协议字段计算稳定 `snapshot_id`；
- manifest 与结果文件可独立校验；
- 对历史批次生成只读 `snapshot_binding.json`，不修改原始图；
- 后续 Build 批次会在 manifest 和逐题 summary 中写入同一个 snapshot ID。

统一协议 A/B 的 Build 快照 ID 相同：

```text
BS_91291da643489661d6af7af0e1774926
```

两者协议身份相同，但 18 题图文件哈希全部不同，因此 P0 v3 绑定的是“协议快照 + 具体
Build 响应内容”，不宣称 Build 内容可确定性复现。

## P0 v3

最终基线的只读清单：

```text
outputs/build_p0_frozen_v3_20261212_final/baseline_manifest.json
```

冻结内容：

- A 硬化图为 Agent 主基线；
- B 硬化图为同协议重复性控制；
- A/B 均为 critical 0/18、路径 10/10；
- Agent 源冲突控制口径为 11 题，baseline/decomposed 均为 EM 0.4545、F1 0.4909；
- Build、故障注入、Agent 和歧义策略的代码/提示词哈希。

## 源冲突档案与统计口径

`configs/question_archive_v1.json` 新增 Q3：

```text
question_id: hybridqa:train:3328b65cda1b542f
status: question_source_conflict
metric_policy: exclude_from_source_conflict_metrics
```

Q13 继续使用 `corpus_unsupported_in_released_package`。两者都不是优化目标。

`configs/metric_evaluation_policy_v1.json` 固定三种口径：

- `raw_all`：保留所有题，仅用于原始重放；
- `optimization_eligible`：排除语料不支撑或源冲突题；
- `source_conflict_controlled`：排除全部归档题，作为主工程指标口径。

`metric_scope_v6.select_rows` 将口径应用到带 `question_id` 的结果行，避免不同报告使用不同
隐含分母。

## 故障注入

新增离线故障注入实验，对原长函数及对应 helper/downstream 注入同类算子错误，测量：

- 函数搜索空间；
- 首次出现异常或空结果前的步骤数；
- 分解前后的定位成本。

本轮 12 题共有 57 个有效故障比较：

| 指标 | baseline | decomposed | 降幅 |
|---|---:|---:|---:|
| 平均函数搜索空间 | 7.05 步 | 3.91 步 | 44.94% |
| 平均首次定位步骤 | 4.21 步 | 2.82 步 | 24.24% |

这说明拆分不只缩短静态函数长度，还降低了定位注入故障时需要检查的执行面。该指标是离线
程序化代理，不等同于人工调试秒数。

## 歧义输出策略

Agent 增加 `exclusive_multi_value_policy`：

- 识别 `only / sole / unique / exactly one`；
- 当唯一性措辞与多个观测值冲突时，禁止选择单个值；
- 可以返回完整观测列表，或带具体冲突证据拒答。

Q3 smoke：

- baseline 和 decomposed 不再选 `1990`；
- 两臂都识别出 `1989/1990/1995` 三年冲突；
- 两臂一致拒答，并在 reason 中完整列出三个值。

该策略不会把冲突伪造成正确答案，但会使 Q3 的 EM/F1 为 0。Q3 已从主工程指标口径排除。

## 最终判断

1. Build 质量门禁已固化，且 P0 v3 绑定具体响应快照。
2. 分解的工程收益已量化为搜索空间下降 44.94%、首次定位步骤下降 24.24%。
3. 无歧义 11 题上 EM/F1 中性，未观察到答案质量提升。
4. 多值/唯一性冲突策略已落实，并优先保证证据忠实性。
5. Compose 两阶段仍无投入依据，暂不启动。

## 产物

```text
outputs/build_p0_frozen_v3_20261212_final
outputs/decomposition_fault_injection_12_20261212_v1
outputs/agent_ambiguity_policy_smoke_q3_20261212_v1
```
