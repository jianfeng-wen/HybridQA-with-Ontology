# 独立构图质量评估

从 TAT-QA 的 test_gold 划分选了 6 张未参与既有实验的表，每张审计 4 个数值单元格，另审计 12 对表格与段落。抽样特意覆盖多层表头、目标与实际值、年度金额与变化金额、地理子集、关联方脚注、重述和无标签合计。按表格内容排除与训练、开发和已使用测试上下文重复的表格。标注及原表清单先落盘固定，构图只读取原表、原段落。本轮评估候选图谱中的语义及证据，分数来自工程侧人工核验与数值自动复核，没有使用数据集中问答分数。

## 字段评分

| 字段 | 正确 | 部分保留 | 错绑 | 缺失 | 适用 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 指标 | 21 | 3 | 0 | 0 | 24 |
| 行角色 | 21 | 0 | 0 | 3 | 24 |
| 列角色 | 23 | 0 | 1 | 0 | 24 |
| 期间 | 17 | 6 | 1 | 0 | 24 |
| 单位 | 21 | 3 | 0 | 0 | 24 |
| 统计口径 | 6 | 13 | 1 | 1 | 21 |

24 条观测均已建图，原始金额证据和归一化数值均核对一致。应用范围有明确原文依据时才打分。字段可由相关的图谱绑定表达，例如重述可保存在期间标签中。只在原文引文中留下信息而未保留为可用于判断的语义，计为部分保留。相关但不完整的指标标签、只保留日期而遗漏财年区间也记为部分保留。错误绑定表示图谱把单元格归给了不同角色、期间或口径。列角色评分接受可从指标、期间和准确表头绑定判断的角色。

典型例子：

- 养老金 Equity securities 的 2020 年目标配置和 2019 年历史配置均为 13%。2020 年观测却引用了历史列组说明，丢失了目标配置属性。
- 研发费用的 245 百万是两期金额差。图谱保留了差额列角色，只绑定了 2019，且未把该值绑定到研发费用行。
- 分部资产表的空行名合计由三分部加 Corporate and eliminations 得出。图谱没有保留合计行类别，并标成三分部范围。
- 三笔金额单位引文写明 RMB，倍率和值正确，观测的结构化币种字段为空。

## 表文对齐

12 对中 8 对正确、3 对部分保留、1 对错绑。亚太收入的脚注正确把中国和日本建为子集。关联方说明只限定 2019 年的一类交易，链接保持为子集。三组同指标、同期间、同口径的金额段落中，有两组将可用的金额引用标成子集，另一组虽然标为 direct，摘录只保留了报表范围说明。这三组没有一组同时满足直接标记和金额引文可用。出现的错绑把 2019 年在线广告营收增长及金额关联到了 2018 年重述的营收占比。逐条判断见表文审计。

本轮为定向小样本和一次工程侧标注。字段评分未涉及 FIBO 映射，也没有改变之前的问答报告口径。

## 文件与字段

| 文件 | 用途 |
| --- | --- |
| `outputs/construction_quality/annotations.json` | 构图前冻结的手工参考。每个单元格记录指标、行角色、列角色、期间、单位和口径，`anchors` 列原表及段落位置。 |
| `outputs/construction_quality/manifest.json` | 记录选中上下文、原数据与标注的内容指纹。 |
| `outputs/construction_quality/report.json` | `fields` 为全样本的字段评级，`tables_by_field` 为逐表汇总，`table_text` 为对齐结果。 |
| `outputs/construction_quality/observation_audit.jsonl` | `expected` 是预先标注，`dimensions` 是实际绑定，`unit_check` 核对单位类型、倍率、币种和归一化值，`ratings` 为逐字段评价及理由。 |
| `outputs/construction_quality/table_text_audit.jsonl` | `label` 是原文确认的表文关系，`links` 记录图谱中的实际链接，`rating` 是两者的核验结论。 |
| `outputs/construction_quality/review_decisions.json` | 保存人工评级、偏差理由及证据快照的哈希，可离线重评分。 |
| `outputs/construction_quality/observation_evidence.jsonl`、`table_text_evidence.jsonl` | 从候选图谱提取的可审计快照，保留原文和图谱证据。 |
| `outputs/construction_quality/graphs/`、`interpretation/`、`sources.jsonl`、`source_profile.json` | 保存候选图、结构解释、原表和段落以及实际构图的上下文清单。 |
| `scripts/prepare_construction_quality.py`、`scripts/audit_construction_quality.py`、`scripts/score_construction_quality.py` | 分别准备冻结样本并解释表格、导出数据以供核验、用固定核验记录离线汇总。 |

