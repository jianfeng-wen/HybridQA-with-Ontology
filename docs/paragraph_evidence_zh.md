# 独立段落证据路径

候选问答先走现有图谱路径。没有图、观测无法定位或观测没有可用文本链接时，可直接在同一份原始报告的段落中检索。已有图谱答案优先。明确的计算计划、财务兼容性校验失败和列表运算不会触发段落兜底。

段落检索按问题和原文的词项重合打分，上限为 6 段。模型只收到问题和候选段落。回答必须提供候选 ID、原文引文及其中的连续答案片段。程序验证位置唯一性，保存原段落中的字符起止下标。多项答案逐项保留片段及引用。程序验证原文出处，解释是否完整、数字是否对应问句口径仍由模型选择及评估检查。

## 结果

| 验证集 | 原路径严格匹配 | 加入段落路径 |
| --- | ---: | ---: |
| 旧开发集纯文本回放 | 0/6 | 1/6 |
| 旧测试集纯文本回放 | 1/8 | 4/8 |
| 新开发集纯文本 | 0/12 | 3/12 |
| 新开发集表格计算对照 | 2/4 | 2/4 |
| 新开发集表格查找对照 | 0/4 | 0/4 |

新开发集按种子 92 选取 10 个上下文，每份 2 道原题，排除既有构图和抽样使用过的上下文及与训练集完全相同的表。10 份表格解释中有 9 份通过，另 1 份因模型引用与原文不一致被拒绝。两组共享图谱尝试，用来度量新段落路径的增量。原正式测试报告继续引用冻结产物。

新纯文本题有 8 道启动段落回退，8 道的候选中均有标注段落，7 道最终引用命中。严格评分中，简短的值或答案短语与标注的完整句子不同也会记为未匹配。另有 3 道纯文本题提前收到图谱数值答案，段落兜底没有复核这些答案。一道旧题选中了标注段落，但该段落中有多个年度数值，模型选错了答案。上面的证据位置命中只衡量来源定位。

原测试集中，长周期递延收入题的既有图谱为空。本轮的独立段落入口从原段落返回 `US$6 million`。可在项目根目录按下述命令复现：

```powershell
python -m fibo_hybridqa.candidate.passage_runtime --paragraph-only --release outputs/frozen_runtime/release.json --source outputs/paragraph_revision/paragraph_only_source.json --question "What is the amount of long-term deferred revenue as at 2018?"
```

去掉 `--paragraph-only` 后，入口先跑图谱路径，再按条件尝试原段落。段落模式复用原模型配置与发布清单。

## 文件与字段

| 文件 | 用途及主要字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/paragraph_evidence.py` | 原始段落排序、模型输出约束、原文定位和证据复核。 |
| `src/fibo_hybridqa/candidate/passage_runtime.py` | 图谱执行与段落回退的统一入口，支持显式只用段落。 |
| `scripts/prepare_paragraph_revision.py`、`scripts/evaluate_paragraph_revision.py` | 锁定新样本及对照题，构建共用的表格解释，执行与汇总。 |
| `tests/test_paragraph_revision.py` | 覆盖空图谱、幻造摘录、未知段落 ID、重叠重复文本、算子拒答和已有图谱答案。 |
| `outputs/paragraph_revision/report.json` | `cohorts` 按来源汇总严格匹配、回退次数、检索命中和引用命中，`fresh_construction` 保存解释缺失及原因。 |
| `outputs/paragraph_revision/replay.jsonl` | 两组逐题记录。 `gold_paragraphs` 为标注位置，`retrieved_gold` 为候选中命中的位置，`quoted_gold` 为最终引用命中的位置。`graph_attempt` 和 `paragraph_attempt` 分别保留被回退的图谱结果和失败的段落尝试。 |
| `outputs/paragraph_revision/paragraph_only_source.json`、`paragraph_only_smoke.json`、`paragraph_cli_smoke.json` | 独立入口的原始输入、脚本运行和命令行回执。`paragraph_selection.selected` 包含 `source_id`、`start`、`end`、`quote` 与 `span`。 |
| `outputs/paragraph_revision/dev_sample.json`、`sources.jsonl`、`source_profile.json`、`interpretation/` | 固定开发样本、原始证据、输入清单及表格解释。 |

