# 从综述到 v6 的 Schema 引导抽取实验

2026-12-15。建议先把 S 中某个问题涉及的类型、主键和关系导出为小模板。在填充 G 时，表格和正文分别保留带来源的观测，再按问题选择依据。此处只做离线实验，未修改 v6 内核、训练门槛和冻结推理。

## 从综述筛选可复用工具

本机 `docs/swj3864.pdf` 是 Li、Garijo 和 Poveda-Villalón 的 *Large Language Models for Ontology Engineering: A Systematic Literature Review*。可对照[综述配套材料](https://github.com/oeg-upm/llm4oe-slr)。第 11 页区分了概念化、编码和对齐，第 23 页讨论逐问题提示，第 32–33 页的表 3 列出评估任务与数据。综述中的公开实验包含不同成熟程度的工具、提示模板和数据集，需分别判断能否迁移。

| 方法 | 对 v6 的用途 | 能直接用到哪一步 |
|---|---|---|
| [Caufield 等的 OntoGPT / SPIRES](https://github.com/monarch-initiative/ontogpt) | 按类读取字段，逐层抽取和规范化实体 | 已运行底层 [LinkML SchemaView](https://linkml.io/linkml/developers/schemaview.html)。完整 SPIRES 还需领域模板、实体词表及模型推理。OntoGPT 所用 Ontology Access Kit 与本项目的 OAK 工具执行器用途不同 |
| [Saeedizade 与 Blomqvist 的分解提示](https://2024.eswc-conferences.org/wp-content/uploads/2024/04/146640137.pdf) | 用领域需要回答的问题限定 Schema 边界 | [提示与实验材料](https://github.com/LiUSemWeb/LLMs4OntologyDev-ESWC2024) 可改写。此处人工选定一个问题并用查询检查，没有运行论文的生成实验 |
| [DRAGON-AI](https://link.springer.com/article/10.1186/s13326-024-00320-3) | 在新增概念之前检索既有相似概念及关系，再补全定义 | 可借鉴检索及候选补全流程。需以足球领域 S 和引用示例重建索引，[结果库](https://github.com/monarch-initiative/dragon-ai-results) 不能充当足球本体 |
| [Dong 等的概念放置](https://github.com/KRR-Oxford/LM-ontology-concept-placement) | 判断新概念应放在哪个父类和子类之间 | 适合在已有层次中增加类型。需要重新构造领域候选和负例，不适合单独裁决 Club 和 Team 是否同一实体 |

## 做了什么实验

领域问题为“某张联赛表中，某支球队所列场地的容量是多少”。从最终 S 选出 Club、homeGround、Stadium、stadiumCapacity 这条路径，读取两端的单字段主键和容量类型。由 LinkML 解析字段范围和别名。这个投影只服务于本次抽取，未保留完整 OWL 语义，不能反向覆盖 S。

以训练 35 张表的已采纳事实引用归纳列名。仅统计逐字引用非空数据单元格的显式事实，按主页面去重。引用过单元格只表明该列可能有关，不能保证列和属性语义相同。训练页上 Team 为 clubName 提供 11 页支持，Venue 为 stadiumName 提供 2 页支持，Kit manufacturer 也曾出现在 clubName 的证据中，但只有 1 页。用两个来源作为探索性筛选门槛。这个门槛也会丢掉只出现一次的有效表头，如 Ground。

从本机 HybridQA 原始表库按年份和联赛文件名筛选白俄罗斯、肯尼亚、法罗群岛、哈萨克斯坦、亚美尼亚和泰国的 Premier League，以及 Malaysia Super League、S.League、Latvian Higher League。排除原 35+15 个主页面，保留 55 个其他主页面上的 74 张表。选题和联赛范围经过数据探索，训练与新表仍可能链接同一篇正文。没有使用问答标签或模型，也没有用原测试题评价效果。

| 匹配方式 | 生成唯一列映射的表 | 覆盖行数 | 无 Capacity 表头仍触发 |
|---|---:|---:|---:|
| 类名与容量标签 | 8 | 72 | 0 |
| 加入至少一页支持的别名 | 53 | 659 | 0 |
| 加入至少两页支持的别名 | 54 | 669 | 0 |

共有 54 张表含 Capacity，另外 20 张没有该列。允许全部单页别名会使一张同时含 Team 和 Kit manufacturer 的表产生歧义。每个字段必须唯一映射且不能占用同一列。此处只衡量计划覆盖，规则包含 Capacity 本身，不能据此估计语义精度。三个对照均由 LinkML 读取，差异来自别名选择。名称对应只在这个任务里成立，未据此声明球队与俱乐部全局等价，也未把同一行直接升级为永久主场关系。

## 表文融合需要保留观测来源

669 行中，18 行存在多链接、缺值或格式问题，28 行场地没有页面链接，623 行有可解析的容量和双向场地链接。正文只通过英文容量表达式提取带字符跨度的数值候选，尚未判定每句话的主语和时间。

| 正文候选和本行的关系 | 全部已链接行 | 仅训练中未见的链接页面对应行 |
|---|---:|---:|
| 数值相同 | 173 | 103 |
| 数值不同 | 260 | 115 |
| 未命中表达式 | 190 | 123 |

260 行数值分歧涉及 69 个页面。1995 年白俄罗斯联赛表的 Dinamo Stadium (Minsk) 列出 50,050，正文明确描述翻修后的 22,246。时间变化、统计口径、链接错误和模式误抽都可能产生分歧。不能默认正文更新、更准确，也不能用当前数值覆盖赛季记录。

借鉴 [W3C 多元关系建模](https://www.w3.org/TR/swbp-n-aryRelations/) 和 [PROV-O](https://www.w3.org/TR/prov-o/)，为表格记录、正文候选分别建节点。保存来源单元格或段落，正文跨度在 observations.json 中。用 RDFLib 重载 Turtle 文件后执行 SPARQL。

| 检索范围 | 623 条已链接记录中会取到多个容量值的行 |
|---|---:|
| 按场地页面合并所有表格 | 321 |
| 按场地页面合并表格及正文候选 | 407 |
| 限定来源表和球队名称 | 0 |

162 个不同场地页面中，55 个在表格里出现过多个容量值。623 个表与球队组合都能查回原表数值。这里检验的是写入和查询能否保留原始观测，无法据此验证现实世界的容量、证明抽取正确率或断言当前 v6 已经混用跨表事实。

## 如何复现

需要原始 HybridQA 目录和本机训练快照。项目根目录的 PowerShell 中执行下列命令。uv 临时环境隔离了 LinkML 和训练依赖，输出路径须全新。

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH=(Resolve-Path src).Path
uv run --no-project --python 3.11 --with linkml-runtime==1.12.1 --with rdflib==7.6.0 python -B scripts/study_linkml_v6.py --train outputs/schema_generalization_full35_test15_seed20261210_v1/train --output outputs/linkml_new
```

本轮文件在 `outputs/linkml_20261215_v3`。template.yaml 为实际模板，support.json 为别名支持页数，tables.json 为样本与列映射，observations.json 和 observations.ttl 为候选证据和查询图，summary.json 为汇总。

下一步优先给观测增加时间限定及主语检查。针对共享场地、同队换场和容量变更设计反例，再用其他领域问题比较单模板与递归模板。只有补上人工核验的正负例，才能评估是否值得接入正式 Build。
