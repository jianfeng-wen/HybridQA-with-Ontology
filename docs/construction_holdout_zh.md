# 构图阶段留出评估

这次比较冻结基线与 `integrated-comparison-period-candidate-v8`。两版共用每张表的一份大模型解释，只比较构图输出。样本和抽查位置在模型运行前锁定，问题和答案没有进入构图输入。

从 TAT-QA 的 `test_gold` 中选了 9 张表，对照此前实验中可读取的 148 个上下文。排除了已知上下文 ID、与训练或开发集完全相同的表格，以及与既有实验重复的归一化表头。表头指纹取数值数据区前最多四行，统一大小写和空白，并替换数字串。这个检查覆盖可观察的表头结构。4 张表可辨认发行人，1 张有业务分部名，1 张有被报告实体名，3 张在原始片段中无可用发行人线索。名称检查使用原文中的名称和别名，无法保证全部样本在公司层面独立，也无法覆盖语义相同但写法不同的表头模板。

## 结果

| 检查 | 冻结基线 | 候选版 |
| --- | ---: | ---: |
| 全表生成的观测数 | 122 | 140 |
| 27 个预标注位置成功构建且数值核对通过 | 19 | 24 |
| 12 个可确认发行人位置成功构建且数值核对通过 | 9 | 9 |
| 期间字段完整正确 | 14 | 23 |
| 单位和倍率完整正确 | 19 | 24 |
| 口径字段完整正确 | 14 | 17 |

9 张表的大模型解释均成功。Roper 片段没有足够证据确认金额倍率，两版均未构建其 3 个抽查位置。评审将初始标注里的倍率假设改为无法从片段核验，单位记为 `not_applicable`，观测仍计入 27 个位置的分母。

24 个规则审计位置由 19 个预期触发和 5 个负例组成。5 个金额倍率正例全部恢复，5 个同比期间正例命中 4 个。9 个新增触发均通过各自的证据核对。来源口径、专门列角色和金额直连分别有 5、3、1 个预期触发位置，本轮均未产生新增触发。其中有 5 个位置的相关语义已由共享解释或原有构图表达，另外 4 个是覆盖缺口。同比分散在两层表头的 `FY19`、`FY18` 与 `%` 是另一个覆盖缺口。表文抽查另发现一处两版共有的错绑，Americas 对应的金额应引用 `$12.9m`，图里的摘录引用了全体合计 `$15.4m`。

## 文件和字段

| 文件 | 用途与字段 |
| --- | --- |
| `annotations.json`、`manifest.json` | 前者记录抽查单元格及语义预期、规则应否触发。后者记录 `release_id`、数据和代码哈希、`sample` 样本清单及 `prior_reports` 既有报告哈希。`identity` 表示发行人线索类别，`header_signature` 是归一化表头指纹。 |
| `sources.jsonl`、`source_profile.json`、`interpretation/` | 构图输入、复用项目现有解释流程所需的上下文索引、每张表共享的解释。索引里的 `development` 是该流程的批次名称，实际样本来自 `test_gold`。 |
| `construction.json`、`graphs/` | 全表构造统计和图谱。`interpretation_sha256` 标识共享解释，`observations` 统计三元组构造前的观测记录，`rule_trigger_counts` 统计全表规则事件。每张图的 `baseline`、`candidate`、`audit` 分别保留两个版本和规则轨迹。 |
| `field_evidence.jsonl`、`field_audit.jsonl` | `raw` 保存源单元格，`expected` 保存预标注，`baseline` 和 `candidate` 保存实际值与维度，`ratings` 保存字段裁决及原因。`partial` 表示只表达了部分语义，`missing` 表示缺少字段或整条观测，`not_applicable` 表示此字段无法从该片段核验。 |
| `rule_evidence.jsonl`、`rule_audit.jsonl` | `expected` 表示是否预期触发，`matches` 保存候选规则事件，`pending` 保存未解析的比较期间，`valid_trigger` 表示触发后是否与源证据一致，`no_trigger_note` 记录已有表达或规则覆盖缺口。 |
| `review_decisions.json`、`table_text_audit.jsonl` | 人工证据核对结果。`shared` 是两版共用的裁决，`baseline`、`candidate` 可记录单版裁决，`links` 记录单元格与段落的关联及理由，`evidence_sha256` 绑定所审核的证据。`context_only` 表示文本只提供范围或定义。 |
| `report.json`、`failure_queue.jsonl` | `fields` 汇总抽查评分，`explicit_issuer_subset` 汇总明确发行人的子集，`full_graph_observations` 统计全表观测，`rules` 汇总触发。失败队列按 `table`、`cell`、`check`、`status` 和 `reason` 保存待处理案例，适用时带 `paragraph`。 |

在项目根目录使用现有 Conda 环境运行 `python scripts/audit_construction_holdout.py` 和 `python scripts/score_construction_holdout.py`，可用已保存的解释重现图谱和评分。`scripts/prepare_construction_holdout.py` 负责最初的样本检查、冻结和模型解释。
