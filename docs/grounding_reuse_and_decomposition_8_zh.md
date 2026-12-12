# Grounding 配置化、审计归集与 8 题分解

## 配置化

- `configs/surface_normalization_v1.json` 定义领域级名称 marker，当前包含 football club 和
  venue 规则。
- `configs/unit_unknown_policy_v1.json` 固定 UNIT_UNKNOWN 的 blocking error 策略，以及 fact、
  reported value、unit 审计范围。

## 输出审计

`function_semantic_audit_v6` 现在统一收集：

- `entity_label_fallback`
- `name_surface_normalized`
- 后续其他 output adaptation

每项包含 test index、field/entity/source evidence，并聚合为 `output_audit_counts`。

## common-fix v2

12 题硬化图：

```text
EM  0.2500 → 0.4167
F1  0.3250 → 0.4500
```

Q3/Q23 提升；Q4/Q14/Q15 恢复历史基线；无新增退化。

## 跨题复用探测

4 个确定性 records helper 在全部兼容题图中执行：

```text
有跨题非空 helper 复用：0/4
跨题非空 downstream 执行：0
```

City helper 在另一题图上能取得 City records，但目标 population downstream 结果为空。
这说明“schema 兼容”不等于“数据与问题语义可复用”。当前不能宣称 grounding 模式已经
带来跨题复用收益。

## 8 题确定性 Repair-side 分解

样本：Q3、Q4、Q6、Q14、Q15、Q19、Q23、Q24。

```text
函数级等价：8/8
downstream 准入：8/8
出现 specialization/adaptation：6/8
Agent answer value 一致：7/8
baseline EM/F1：0.5000 / 0.5500
decomposed EM/F1：0.5000 / 0.6125
```

Q3 的 decomposed arm 从弃答变为返回多个年份，F1 有所提升，但 EM 不变；其余 7 题值一致。
Q23、Q24 的 downstream 仍是 pipeline，因此没有产生简单模式。

18 题自动扩展、未拆分原因和 Build critical 审计见
`docs/auto_decomposition_18_zh.md`。该报告补充了 12 个可拆分函数的最长步数与
substantive operator 降幅，但不替代这里的 8 题 Agent 端到端对照。

统一 Build 协议和新的 12 题 Agent 对照见
`docs/build_repeatability_agent_12_zh.md`：排除源冲突 Q3 后，11 个无歧义题两臂 EM/F1
完全一致；decomposed 的调用和 trace 事件更多，尚无运行效率收益。

## 决策

- Repair-side 拆分机制在 8 题上保持结构和执行稳定。
- 跨题精确复用尚未得到证据，Decomposed 指标收益也不改变 EM。
- 暂不启动 Compose 两阶段生成。下一步应寻找真正共享同一 records helper 和 downstream
  语义的题目簇，或设计更一般的“实体集合 → 下游问题”复用模式。
