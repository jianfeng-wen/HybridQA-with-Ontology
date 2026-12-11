# Build 冻结、Repair-side 分解与端到端传导

## Build P0 基线

冻结产物：`outputs/build_p0_frozen_20261212_v1`。

```text
12/12 Build completed
critical 0/12
path probes 9/9
association completion 156/157
quarantine rate 0.045%
```

baseline manifest 固定了 Build 提示词、identity/quality/source-units/evidence
代码和 38 个产物文件哈希。后续实验以该 manifest 为对照。

## Repair-side decomposition

Q3 的分解试点：

- 输入保留纯 pipeline `get_club_cup_winners_cup_win_years`；
- 复用已准入 records helper `club_cup_winners_cup_title_records`；
- Repair-side 新增 `cup_winners_cup_title_win_years`，分类为 adaptation；
- 新函数通过执行测试和正式准入；
- Agent 实际完成 `records helper → adaptation` 两步 handoff。

函数级对照：

```text
baseline pipeline value: [1989, 1995, 1990]
decomposed chain value:  [1989, 1995, 1990]
functional_equivalence: true
records_handoff_success: true
```

Agent 层没有形成等价答案：

```text
baseline Agent:   1989，EM/F1 0
decomposed Agent: abstain，EM/F1 0
```

原因是图同时给出三个年份；baseline Agent 选择首值，decomposed Agent 因多值歧义
拒答。这不是 records handoff 失败，而是 Agent 对多值答案的决策策略不同。

## 12 题端到端

硬化 Build 图 → 原有同题函数库 → Agent → 官方评分：

| 指标 | 历史同题 | 硬化 Build | Delta |
|---|---:|---:|---:|
| EM | 0.2500 | 0.2500 | 0.0000 |
| F1 | 0.3250 | 0.2500 | -0.0750 |

逐题变化：

- 提升：Q3、Q23，各增加 1 EM。
- 退化：Q4、Q14，各减少 1 EM；Q15 的 F1 从 0.4 降到 0。
- 不变：Q1、Q2、Q6、Q12、Q19、Q24、Q34。

退化原因：

- Q4：Stadium 实体存在，但函数投影的 `stadiumName` 为 null；正确值只在实体 label/trace
  中，函数没有 fallback。
- Q14：CityPopulation 所需数值和单位未被历史函数接口正确暴露。
- Q15：表格值 `Lusitanos` 按 source-fidelity 保留，历史答案表面形式为 `FC Lusitanos`，
  官方 F1 受到表面形式惩罚。

没有根据 Gold 回改 Build 或函数。

## 结论

1. Build P0 可以冻结为后续实验基线。
2. Repair-side 分解机制技术上可行：adaptation 准入、records handoff 和函数级等价均成功。
3. 当前端到端收益被函数属性 fallback、数值单位接口和答案表面形式抵消。
4. 暂不应直接扩大 Compose 两阶段生成。应先扩大 Repair-side 分解样本，并修复独立于
   Gold 的函数接口问题：
   - entity label 与声明属性之间的受控 fallback；
   - 数值属性的 null/unit 状态传播；
   - 答案表面形式与 source-fidelity 的明确选择策略。
