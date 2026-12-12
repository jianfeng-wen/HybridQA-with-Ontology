# Build 重复性、定向硬化与 12 题 Agent 对照

## 实验链路

本轮按以下顺序执行：

1. 使用完全相同的 Prompt、Schema、Source Units、模型和请求参数独立运行 A/B 两轮 18 题
   Build；
2. 比较请求键和图哈希，区分“输入/协议不同”与“同请求的生成方差”；
3. 对统一协议下稳定出现的类域错配、关联路径误判做定向硬化；
4. 在硬化后的 A 图上重新进行自动分解，不使用旧图选择的拆分参数；
5. 对重新得到的 12 个有效拆分题运行 baseline/decomposed Agent 双臂实验。

实验参数：

```text
model: deepseek-v4.1-flash
protocol: openai
temperature: 0
streaming: true
thinking: disabled
max_output_tokens: 65536
```

## Build 重复性

未硬化的统一协议 A/B：

```text
同请求键：18/18
图完全一致：0/18
请求身份不一致：0
协议/输入清单不一致：0
critical 状态翻转：1（Q11）
```

这 18 题在 temperature=0 下仍全部产生了不同的图内容，说明请求级确定性参数不能保证服务端
生成确定性。差异不只是措辞：Q3 两轮对象事实分别为 162 和 74 条；Q6 为 65 和 66 条。

旧 `build_generalization_18_commonfix_20261212_v1` 不能用于估计本轮方差：

- 没有 `batch_manifest.json`；
- 与统一协议 A 的请求键一致数为 `0/18`；
- 同图数为 `0/18`。

旧批次的 3 个 critical 至少包含协议/输入身份不同带来的差异，不能直接归因于同一请求的随机
采样。

## 定向硬化

### 1. 类域和范围错配

当模型引用的实体确实存在，但其类不符合属性 domain/range 时，现在将其记录为
`domain_range_mismatch` warning 和 `schema_boundary_omissions`，不把无效事实送入图。
这与“未知 ID 或歧义引用”分开，后者仍为 critical 并进入 quarantine。

本轮效果：

- Q6 的 Stadium 更名事实不再作为 Club 关系进入图；
- Q11 偶发的 `ClubFormation` 使用 Club 域属性不再形成未知引用 critical。

### 2. Requirements coverage 失败时的路径探针

当 `requirement_coverage.json` 本身包含 `error`、没有 covered concepts 时，不再把 Schema
中的全部关联类都推断成必需路径，只记录 `requirements_coverage_unverified` warning。
Q9 因此不会再产生三个没有需求依据的关联路径 critical。

### 3. 零模型重放

使用 A/B 的原始 Build 响应重新执行当前硬化代码：

| 指标 | A | B |
|---|---:|---:|
| Build 完成 | 18/18 | 18/18 |
| critical 题 | 0/18 | 0/18 |
| 路径探针 | 10/10 | 10/10 |
| quarantine | 2 | 4 |
| Schema 边界省略 | 1 | 3 |
| coverage 未验证题 | 1 | 1 |

硬化后没有新增隔离；相对未硬化 A/B，实际 quarantine 分别从 3→2、7→4。

## 12 题 Agent 双臂实验

在 A 硬化图上重新运行自动分解：

```text
有效拆分：12/18
最长函数步数平均下降：34.75%
substantive operator 数平均下降：33.19%
出现 specialization/adaptation：12/12
```

本轮 12 题：

```text
3/4/5/6/7/10/11/14/15/19/24/34
```

函数级和 Agent 结果：

| 口径 | 题数 | baseline EM/F1 | decomposed EM/F1 | 函数等价 | Agent一致 |
|---|---:|---|---|---:|---:|
| 全部完成题 | 12 | 0.5000 / 0.5333 | 0.4167 / 0.4917 | 12/12 | 11/12 |
| 排除 Q3 | 11 | 0.4545 / 0.4909 | 0.4545 / 0.4909 | 11/11 | 11/11 |

Q3 是明确的源冲突：

- 问题写 “the only time Sampdoria won”；
- Gold 为 `1990`；
- 原表同一行写 `1989, 1990, 1995`；
- baseline 单函数把三年列表压缩成 `1990`，恰好命中 Gold；
- decomposed 保留三个年份，因此 EM=0、F1=0.5。

这不是拆分逻辑错误。Q3 在源级完成裁定前应从聚合指标中单独标记，不能把“忠实返回全部
证据”当作函数拆分退化。

## 工程收益与成本

无歧义的 11 题中：

- 函数级等价 11/11；
- Agent 答案一致 11/11；
- EM/F1 完全一致。

Agent 执行面：

- baseline 函数调用 7 次，decomposed 11 次；
- baseline Agent 事件 26 个，decomposed 37 个。

因此当前没有证据表明拆分降低了运行时间或调用次数。它的实际收益是：

- 最长函数逻辑面显著缩小；
- 中间 records 与下游投影分别可检查；
- Q3 这类歧义在 decomposed trace 中显式暴露，而 baseline 可能通过单点压缩掩盖冲突。

## 决策

1. Build 硬化的质量门禁已稳定：A/B 两轮均 `critical 0/18`。
2. 精确抽取内容仍不稳定：图完全一致为 `0/18`，因此后续实验必须固定具体 Build 快照。
3. Repair-side 分解在 11 个无歧义题上没有伤害，但也没有提升 EM/F1；工程价值目前主要是
   可解释性和单函数复杂度下降。
4. Q3 需要单独标记为源冲突控制题，不进入默认聚合，也不通过修改函数迎合 Gold。
5. 暂不启动 Compose 两阶段。现有证据不支持其投入产出比，下一阶段应先做歧义答案策略和
   更直接的排错效率评测。

## 产物

```text
outputs/build_repeatability_18_20261212_a_v1
outputs/build_repeatability_18_20261212_b_v1
outputs/build_repeatability_audit_18_20261212_v1
outputs/build_hardening_replay_18_20261212_a_v1
outputs/build_hardening_replay_18_20261212_b_v1
outputs/auto_decomposition_18_after_build_hardening_a_20261212_v1
outputs/auto_decomposition_agent_12_after_hardened_graph_rerun_20261212_v1
outputs/auto_decomposition_agent_12_analysis_20261212_v1
```

快照 ID、源冲突统计口径、故障注入工程指标和歧义输出策略见
`docs/snapshot_fault_ambiguity_v1_zh.md`。最终 P0 v3 位于
`outputs/build_p0_frozen_v3_20261212_final`。
