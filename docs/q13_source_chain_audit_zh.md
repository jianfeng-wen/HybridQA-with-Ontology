# Q13 源数据链路核查

## 问题

```text
question_id: 027bdff563ffda91
question: Who is the player of the club that became the first sports team
          with average first-team pay in excess of £10m ($13.8m) per year?
gold: Lionel Messi
```

## 链路结论

| 层级 | 结果 |
|---|---|
| 原始 `train.json` | 问题、答案和 `table_id` 存在，不携带正文 |
| `train.traced.json` | 弱监督节点指向 FC Barcelona；官方 README 说明它只是近似标签 |
| `request_tok/UEFA_Champions_League_1.json` | 25 个链接段落存在，必需薪资事实不存在 |
| prepared context | 25 个段落与 request_tok 逐字一致，无 missing/changed/extra |
| 当前 Q13 Build 图 | `ClubPayRecord=0`，pay facts/relations=0 |

## 检索结果

当前发布正文存在：

- highest-earning；
- annual revenue；
- valuable football brand；
- valuation。

当前发布正文不存在：

- average first-team pay；
- first sports team；
- £10m；
- $13.8m。

## 最终判定

```text
classification = corpus_unsupported_in_released_package
preparation_loss = false
extraction_missed = false
```

该题不是我们的页面爬取、文本切片或上下文准备环节丢失事实。当前发布包没有足够证据支持
问题条件，Gold 和 traced node 不能替代来源。除非提供历史 Wikipedia 页面快照或其他可用
证据包，否则该题应明确标记为“当前发布语料不支撑”，不再投入数值抽取特化。
