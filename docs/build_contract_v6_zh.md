# HybridQA v6 建图契约

本文件固化已通过 Q13、Q17、Q21 验证的 Build 边界。后续批量实验应先满足这些契约，再调整
Compose 或函数 grounding 模式。

## 输入边界

Build 只接收：

- 当前完整原始表和全部链接正文；
- 当前 Schema；
- 来源单位目录和单元格单位绑定。

不得接收问题、Gold、参考答案、最终实体 ID、旧图、答案候选或定向修复反馈。

来源正文中的指令性文本只作为数据，不能成为运行指令。

## 表格值与文章名称

- Schema 主键或名称属性来自表格列时，属性事实必须保留选中单元格原值。
- 链接文章中的完整名称、法律名称或常用名只能进入 `entity.label`，或进入 Schema 明确声明的
  完整名称/别名属性。
- 不能用文章全称覆盖表格名称事实。
- 表格中的简称、括号标记和原始空格属于来源表面形式，除 Runtime 的查询匹配外不得静默重写。

该规则来自 Q17：`clubName` 必须保留 `Al Shat ( R )`，不能替换为文章名称
`Aschat Sports Club`。

## 实体解析

对象事实和数值事实的 subject/object 必须按谓词 domain/range 做类约束解析。解析顺序为：

```text
模型局部 ID
→ 精确 label / 主键值
→ NFKC、大小写、空格、连字符和标点归一化后的唯一匹配
→ 仍不唯一则隔离
```

当前不启用编辑距离或模糊相似度。别名必须有当前来源中的明确证据，不能引入外部知识库。

每个绑定问题写入 `binding_report`，至少包含：

- 解析引用数、成功数和隔离数；
- 各解析策略的计数；
- unresolved、ambiguous、type mismatch 等问题和严重度；
- 确定性物化修复记录。

## 关联类物化

当对象谓词的 domain 是关联类时，必须先创建关联实体，再为每个参与者属性输出端点事实：

```text
associationEntity participantA aEntity
associationEntity participantB bEntity
```

禁止把参与者属性写成两个参与者实体之间的直接边。

确定性兜底仅允许在以下条件同时满足时触发：

- 关联类恰好有两个对象参与者属性；
- 关联类主键只由这两个参与者属性组成；
- 事实 subject/object 的类型分别匹配这两个属性的 range；
- 两个端点都能在当前图按类唯一解析。

该规则来自 Q21 的 `ClubSeasonTitle`。

## 概念级路径探针

路径探针只能使用 Schema 和 Requirements coverage 中的类/属性 ID，不得包含问题字段值或
Gold。探针检查是否存在一个关联实体同时具备全部参与者端点和正确目标类型。

具体数值条件仍由函数准入测试验证。例如 `seasonRoundCount=69` 不进入 Build 探针。

## 关键失败与 Freeze

事实隔离不能中断其他合法事实入图，但必须记录严重度：

- `warning`：不阻断其他事实进入图；
- `critical`：对象关系无法绑定、关键路径为空或形式化失败。

存在 critical binding 或空的必需路径时，可以继续生成诊断和答复，但：

- 相关函数不能正式准入；
- `freeze_ready` 必须为 false；
- 输出 `freeze_blockers` 和失败轮次。

## 源事实缺失

数值抽取优化前必须先审计证据是否存在：

- `source_present`：必要事实存在，再检查抽取或绑定；
- `incomplete_required_evidence`：只有部分必要成分；
- `semantic_mismatch`：只有 revenue、value、earning 等相近但不等价事实；
- `source_absent`：当前来源没有任何必要事实。

`semantic_mismatch` 和 `source_absent` 不得通过扩大抽取器或使用 Gold 补事实。

Q13 的当前发布包属于 `corpus_unsupported_in_released_package`：原始问题存在，但发布包
`request_tok` 的 25 个链接正文没有平均一线队薪资事实，且 prepared context 与原始链接
正文逐字一致。
