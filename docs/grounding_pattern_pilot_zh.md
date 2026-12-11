# Grounding pattern Compose 试点

## 试点一：仅优化提示词

修改 `compose.md`：

- 明确 reuse → specialization → adaptation → pipeline 的选择顺序；
- 要求 long pipeline 检查 entity_records 中间边界；
- 禁止用 lookup 重新获取已提供记录。

4 题 Compose-only 结果：

```text
完成：3/4
可用函数：2
specialization：0
adaptation：0
至少一个简单模式的题：0/4
```

Q3、Q4 仍生成 pipeline；Q14 没有函数通过执行测试；Q24 因 forward reference 校验失败。

## 试点二：结构化 grounding_context

新增结构化上下文：

- covered association class 和 participant edges；
- 推荐 entity_records 中间类；
- query_literals_used=false、uses_gold=false。

相同 4 题结果没有变化：

```text
完成：3/4
可用函数：2
specialization：0
adaptation：0
至少一个简单模式的题：0/4
```

## 结论

当前一次性 Compose 主要倾向生成可直接回答问题的 monolithic pipeline。即使提示词和结构
上下文都指出 records boundary，模型仍不会可靠地产生两层工具：records helper + downstream
specialization/adaptation。

因此不能宣称 grounding 模式优化产生收益，也不应继续只堆叠自然语言约束。下一轮需要结构化
机制，优先考虑：

1. 两阶段 Compose：先生成 grounding plan，再按 plan 编译函数；
2. 在 records helper 被准入后，启动一次 downstream decomposition repair；
3. 对 long pipeline 的 entity_records 边界做可定位但不阻塞的拆分建议，并由 Repair 第二轮
   生成和测试替代函数。

在这些机制完成前，暂停扩大 grounding 实验。

产物：

- `outputs/grounding_pattern_pilot_4_20261212_v1`
- `outputs/grounding_pattern_pilot_4_20261212_v2`
