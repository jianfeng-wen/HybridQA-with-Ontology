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

## 可选验证器

`resolve_entities(..., verifier=callback)` 预留了 OLaLa 式二元验证接口。
验证器接收候选特征并返回 `same/different/unknown`。当前主流程尚未默认调用
LLM 验证器，避免把模型分数直接当成同一实体证明。

## 当前边界

- 尚未解析 wiki redirect 到最终 URI；
- 尚未接入 Wikidata QID 或通用外部实体库；
- 尚未默认启用 LLM pairwise/listwise 验证；
- 尚未学习别名和阈值；
- `unknown` 目前只记录，不进入主动学习队列。

这些是后续实体消歧优化的主要扩展点。
