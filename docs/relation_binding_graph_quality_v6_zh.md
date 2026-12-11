# 关系物化、确定性绑定与建图门禁 v6

## 本轮目标

本轮只修复建图侧的 P0 问题：

- 关联类事实必须物化为关联实体和参与者端点多条事实。
- 对象事实的 subject/object 必须先做 class-scoped 类型绑定。
- 名称解析只启用精确 label 和确定性归一化，不启用模糊匹配。
- 关键概念路径为空时阻断正式 freeze。

本轮不修改 Compose、函数拆分策略、数值抽取或 Gold 使用边界。

## 关系物化契约

当对象属性的 domain 是关联类时，合法结构是：

```text
associationEntity participantA aEntity
associationEntity participantB bEntity
```

不能用 `aEntity participantA bEntity` 作为直接简写。Build 提示词新增了
`Reified association contract`，要求模型先创建关联实体，再输出每个参与者属性。

确定性归一化器还提供一个保守的兜底：当关联类恰好有两个参与者属性，
事实的两个端点分别符合这两个属性的 range，且关联类主键只由这两个参与者
属性组成时，可把倒置简写恢复为关联实体和两条端点事实。该修复不调用模型，
不使用问题或 Gold，并记录在 `binding_report.repairs`。

## 确定性实体解析

解析顺序固定为：

```text
模型局部 ID
→ 精确 label / 主键
→ NFKC、大小写、空格、连字符和标点归一化后的唯一 label / 主键
→ 仍不唯一则隔离
```

所有候选都先按谓词 domain/range 过滤。不同类之间的同名候选不会被全局模糊
匹配合并；本轮没有启用编辑距离或相似度阈值。

输出 `binding_report`，包括：

- 成功绑定数量和策略分布；
- unresolved、ambiguous、type mismatch 等结构化问题；
- 每个问题的 `warning/critical` 严重度；
- 确定性 reification repair 的数量和映射。

实体或数据事实校验失败继续隔离。对象事实存在 critical 绑定问题时保留问题
事实和报告，但禁止正式冻结。

## 概念级路径探针

`graph_quality_v6.py` 从当前 Requirements coverage 中选择关联类及其参与者
属性，只生成结构探针：

```json
{
  "association_class": "ClubSeasonTitle",
  "edges": [
    {"property_id": "titleClub", "target_class": "FootballClub"},
    {"property_id": "titleSeason", "target_class": "LeagueSeason"}
  ],
  "query_literals_used": false
}
```

探针不包含 `69`、`1960s` 等查询字面值，也不使用 Gold。它只检查是否存在一个
关联实体同时具备全部参与者端点和正确目标类型。具体查询值仍由函数准入测试
验证。

## Freeze 语义

`freeze_ready` 现在要求同时满足：

- 至少有一个已验证函数；
- 没有 runtime blocker；
- 每题 graph quality 通过；
- 每题 ontology review 通过。

同时输出 `freeze_blockers` 和 `rounds_with_graph_quality_failures`，避免把
“程序没有抛异常”误认为训练闭包通过。

## Q21 验证

旧 Build 响应零模型重放：

```text
旧结果：99 entities / 2 object facts / 43 quarantined
新结果：99 entities / 88 object facts / 0 quarantined
恢复 ClubSeasonTitle：43
概念路径：1/1 passed
club_winning_season_with_rounds(69)：Al-Talaba
```

使用新 Build 提示词真实重构图：

```text
100 entities / 89 object facts / 62 data facts / 0 quarantined
模型直接生成 ClubSeasonTitle：43
确定性 reification 兜底次数：0
概念路径：1/1 passed
函数准入：club_name_in_decade、club_winning_season_with_rounds 均 accepted
```

真实新图上的 Agent 输出 `Al-Jamea`，官方 F1 为 0.5。剩余差异是名称完整度
（Gold 为 `Al-Jamea Football Club`），不是赛季到冠军路径缺失。没有依据 Gold
回改函数或图。

产物：

- `outputs/relation_binding_q21_replay_20261212_v1`
- `outputs/relation_binding_live_build_q21_20261212_v1`
