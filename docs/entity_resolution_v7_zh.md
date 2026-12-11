# 实体解析与合并 v7

v7 采用“候选生成与合并决策分离”的高精度策略。词面相似度只产生候选，
不能单独触发实体合并。

## 候选生成

`entity_resolution_v7.py` 对同一 Schema class 内的实体生成候选：

- 相同 wiki URI；
- 相同 Schema primary key；
- 相同规范标签或声明别名；
- 同前缀 blocking；
- 高词面相似度；
- 共享图关系邻居作为验证特征，不单独作为合并依据。

小图会对 class 内实体做有界比较；大图优先使用 URI、primary key、别名和
blocking 索引，避免无界 O(n²)。

## 决策

每个候选输出 `same`、`different` 或 `unknown`：

- `same`：同 class、同 URI；或同 class、同 primary key；
- `different`：不同 primary key、不同 URI 且无共享 key、国家/生日/成立年等
  来源事实冲突，或证据不足；
- `unknown`：别名重叠、高词面相似、缩写匹配或共享邻居，但缺少强标识符。

只有 `same` 进入 union-find。传递合并时会再次检查 URI 和 primary key，
阻止 A 与 B、B 与 C 强匹配但 A 与 C 标识符冲突的链式错误。

## 合并结果

自动合并保留：

- 保留实体 ID；
- 旧实体 ID 到 `aliases`；
- 不同标签到 `label_variants`；
- 全部 evidence 和 `chunk_ids`；
- 重写后的 object/data fact；
- `entity_resolution` 完整候选与决策记录；
- `merge_ledger.entity_resolution` 摘要和 SHA-256。

`unknown` 候选不删除、不物理合并，作为后续 LLM pairwise verifier 或人工审核
输入。

## Pairwise LLM 验证器

`entity_pair_verifier_v7.py` 实现了 OLaLa 式二元验证接口。规则层只把
`unknown` 候选送入模型，强 URI、primary key 和冲突决策不会调用 LLM。

默认配置：

```dotenv
ENTITY_PAIRWISE_MODE=off
ENTITY_PAIRWISE_THRESHOLD=0.85
ENTITY_PAIRWISE_MAX_CANDIDATES=16
ENTITY_PAIRWISE_MAX_TOKENS=1200
```

每次验证只接收：

- 两个候选的 class、标签、别名、wiki URI、primary key 和 evidence；
- 相关 data/object facts；
- 共享邻居；
- 规则特征和冲突信号。

不接收问题、标准答案、EM/F1 或完整原始上下文。输出固定为：

```json
{
  "decision": "same",
  "confidence": 0.93,
  "reason": "Same URI and compatible career context.",
  "evidence_refs": ["cell:8:0", "passage:a5f6"]
}
```

验证器会拒绝模型编造的 evidence source_id；`same/different` 必须至少引用一条
真实 pair evidence。低于置信度阈值的 `same/different` 会降级为 `unknown`。
每次调用使用独立缓存和请求键，并写入 `entity_resolution.verifier_receipts`。

当 unknown 候选超过预算时，按别名、标签相似度、缩写和共享邻居排序，只验证
前 N 个，其余明确记录为 `verification_budget_exhausted`。

三题消融中，pairwise `on/off` 都是 `2/3 EM`、`F1 93.33%`，没有产生答题
收益；开启后减少少量重复实体和 binding issues，但每题增加最多 4 次模型调用。
因此默认关闭。需要实体清理诊断时显式设置 `ENTITY_PAIRWISE_MODE=on`。

## 当前边界

- 尚未解析 wiki redirect 到最终 URI；
- 尚未接入 Wikidata QID 或通用外部实体库；
- 尚未学习别名和阈值；
- `unknown` 目前只记录，不进入主动学习队列。

这些是后续实体消歧优化的主要扩展点。
